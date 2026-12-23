"""The scripts of the phone page share one global scope, so two parts must not declare the same name."""
import re
import shutil
import subprocess

import pytest

from tgvault.app import UI
from tgvault.phone import PhoneApp


def scripts():
    return ["app.js", *(f"phone/{name}.js" for name in PhoneApp.ui_files("js"))]


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node.js")
def test_scripts_fit_together(tmp_path):
    page = tmp_path / "page.js"
    page.write_text("\n".join((UI / s).read_text(encoding="utf-8") for s in scripts()), encoding="utf-8")
    r = subprocess.run(["node", "--check", str(page)], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr[:600]


def test_no_function_is_replaced_by_accident():
    """JavaScript does not complain when a later script declares a function of the same name again."""
    where = {}
    for s in scripts():
        for name in re.findall(r"^(?:async )?function\*? (\w+)", (UI / s).read_text(encoding="utf-8"), re.M):
            where.setdefault(name, []).append(s)
    assert not {n: w for n, w in where.items() if len(w) > 1}
