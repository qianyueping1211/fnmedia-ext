"""custom: 通过飞牛应用中心升级（签名确认、10900 重试、回退热替换）。"""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import appcenter  # noqa: E402
import updater  # noqa: E402

E = appcenter.AppCenterError


class Fake:
    def __init__(self, pv=None, submit_errors=(), status_seq=(2,), installed=True,
                 version="1.4.1063", update_info_probe=10030):
        self.pv = pv
        self.submit_errors = list(submit_errors)
        self.status_seq = list(status_seq)
        self.installed = installed
        self.version = version
        self.probe = update_info_probe
        self.calls = []

    def __call__(self, route, payload):
        self.calls.append((route, payload))
        if route == "/rpc/v1/update/info":
            if not payload:
                raise E(self.probe)
            d = {"wizardInfo": {"installedVolumeID": 1, "hasWizard": False}}
            if self.pv is not None:
                d["packageVerification"] = self.pv
            return d
        if route == "/rpc/v1/download/task":
            return {"downloadTaskId": "d1"}
        if route == "/rpc/v1/download/status":
            return {"status": 2, "appName": "fnmedia-ext", "version": self.version,
                    "installed": self.installed, "packageType": "fpk"}
        if route == "/rpc/v1/update/task":
            if self.submit_errors:
                raise E(self.submit_errors.pop(0))
            return {"taskId": f"t{len(self.calls)}"}
        if route == "/rpc/v1/common/status":
            st = self.status_seq.pop(0)
            if isinstance(st, Exception):
                raise st
            return {"status": st}
        raise AssertionError(route)

    def submits(self):
        return [p for r, p in self.calls if r == "/rpc/v1/update/task"]


def ac(fake):
    return appcenter.AppCenter(call=fake, sleep=lambda s: None)


class ManifestVersionTests(unittest.TestCase):
    def test_encoding_matches_build(self):
        self.assertEqual(appcenter.manifest_version("1.4.1-custom.63"), "1.4.1063")
        self.assertEqual(appcenter.manifest_version("v1.5.0-custom.7"), "1.5.7")


class FlowTests(unittest.TestCase):
    def run_flow(self, fake):
        a = ac(fake)
        a.available()
        payload = a.stage(Path("/tmp/x.fpk"), "1.4.1063")
        tid = a.submit(payload)
        return a, payload, tid, a.wait(payload, tid)

    def test_verified_no_confirmation(self):
        f = Fake(pv={"status": "verified", "fingerprint": "fp"})
        self.run_flow(f)
        self.assertNotIn("signatureConfirmation", f.submits()[0]["systemParameters"])

    def test_unverified_attaches_fresh_fingerprint(self):
        for st in ("unsigned", "invalid", "unavailable"):
            f = Fake(pv={"status": st, "fingerprint": "fp-" + st})
            self.run_flow(f)
            self.assertEqual(f.submits()[0]["systemParameters"]["signatureConfirmation"], "fp-" + st)

    def test_missing_fingerprint_not_submitted(self):
        f = Fake(pv={"status": "invalid"})
        a = ac(f)
        with self.assertRaises(E):
            a.submit(a.stage(Path("/tmp/x.fpk"), "1.4.1063"))
        self.assertEqual(f.submits(), [])

    def test_10900_on_submit_retries_with_new_info(self):
        f = Fake(pv={"status": "unsigned", "fingerprint": "fp"}, submit_errors=[10900, 10900])
        self.run_flow(f)
        self.assertEqual(len(f.submits()), 3)
        infos = [p for r, p in f.calls if r == "/rpc/v1/update/info" and p]
        self.assertEqual(len(infos), 3)  # 每次都重新读取凭据

    def test_10900_three_times_fails(self):
        f = Fake(pv={"status": "unsigned", "fingerprint": "fp"}, submit_errors=[10900] * 3)
        a = ac(f)
        with self.assertRaises(E) as cm:
            a.submit(a.stage(Path("/tmp/x.fpk"), "1.4.1063"))
        self.assertIn("重新确认", str(cm.exception))

    def test_10900_while_polling_resubmits_once(self):
        f = Fake(pv={"status": "unsigned", "fingerprint": "fp"}, status_seq=[E(10900), 1, 2])
        self.run_flow(f)
        self.assertEqual(len(f.submits()), 2)
        f2 = Fake(status_seq=[E(10900), E(10900)])
        with self.assertRaises(E):
            self.run_flow(f2)

    def test_identity_mismatch_unavailable(self):
        with self.assertRaises(appcenter.Unavailable):
            ac(Fake(version="1.4.1062")).stage(Path("/tmp/x.fpk"), "1.4.1063")
        with self.assertRaises(appcenter.Unavailable):
            ac(Fake(installed=False)).stage(Path("/tmp/x.fpk"), "1.4.1063")

    def test_no_interface_unavailable(self):
        with self.assertRaises(appcenter.Unavailable):
            ac(Fake(update_info_probe=404)).available()


class UpdaterIntegrationTests(unittest.TestCase):
    def setUp(self):
        self._snap = dict(updater._STATE)

    def tearDown(self):
        updater._STATE.clear()
        updater._STATE.update(self._snap)

    def test_appcenter_submitted_keeps_installing(self):
        f = Fake(pv={"status": "unsigned", "fingerprint": "fp"}, status_seq=[2])
        with patch.object(updater, "_persist"):
            done = updater._try_appcenter_upgrade(Path("/tmp/x.fpk"), {"version": "1.4.1-custom.63"}, ac(f))
        self.assertTrue(done)
        self.assertEqual(updater._STATE["status"], "installing")
        self.assertEqual(updater._STATE["method"], "appcenter")
        self.assertEqual(updater._STATE["updated_version"], "1.4.1-custom.63")

    def test_unavailable_falls_back(self):
        with patch.object(updater, "_persist"):
            self.assertFalse(updater._try_appcenter_upgrade(
                Path("/tmp/x.fpk"), {"version": "1.4.1-custom.63"}, ac(Fake(update_info_probe=404))))

    def test_rejected_is_error_and_retryable(self):
        f = Fake(pv={"status": "unsigned", "fingerprint": "fp"}, submit_errors=[10900] * 3)
        with patch.object(updater, "_persist"):
            updater._try_appcenter_upgrade(Path("/tmp/x.fpk"), {"version": "1.4.1-custom.63"}, ac(f))
        self.assertEqual(updater._STATE["status"], "error")
        # 不留禁止重试的状态：start_update 只拦 checking/downloading/installing
        self.assertNotIn(updater._STATE["status"], ("checking", "downloading", "installing"))


if __name__ == "__main__":
    unittest.main()
