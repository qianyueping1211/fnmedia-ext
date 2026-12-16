"""custom: 飞牛 cmd 脚本缺可执行位时启动自愈 + 更新脚本里补 chmod。"""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))
import updater  # noqa: E402


class ExecBitTests(unittest.TestCase):
    def test_ensure_exec_bits_fixes_cmd_main(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "packaging/fpk/cmd").mkdir(parents=True)
            (root / "deploy").mkdir()
            main = root / "packaging/fpk/cmd/main"
            main.write_text("#!/bin/bash\n")
            main.chmod(0o644)
            sh = root / "deploy/install.sh"
            sh.write_text("#!/bin/bash\n")
            sh.chmod(0o755)
            fixed = updater.ensure_exec_bits(root)
            self.assertEqual(fixed, ["packaging/fpk/cmd/main"])
            self.assertEqual(main.stat().st_mode & 0o777, 0o755)

    def test_upgrade_script_chmods(self):
        src = Path(updater.__file__).read_text(encoding="utf-8")
        self.assertIn('chmod 755 "$ROOT"/packaging/fpk/cmd/*', src)

    def test_repo_files_tracked_executable(self):
        import subprocess
        root = Path(__file__).resolve().parents[1]
        out = subprocess.run(["git", "ls-files", "-s", "packaging/fpk/cmd/main"], cwd=root,
                             capture_output=True, text=True).stdout
        if out:
            self.assertTrue(out.startswith("100755"))


if __name__ == "__main__":
    unittest.main()
