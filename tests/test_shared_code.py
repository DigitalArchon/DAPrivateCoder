"""The DA apps' shared TEE and Private Mode code is one copy (the cross-app security standard, Nov
2026): llm/tee.py, private_mode.py, dcap.py, nras.py and ethsig.py are DA Toolkit's, sdk_guard.py
SealedLore's (which DA Toolkit's is), line for line but their imports and the app's name. Drift is a
failing test here, not a finding in a review: a change is made in DA Toolkit's copy first, then copied.
tinfoil_direct.py names this app's folder variable (DAPRIVATECODER_TINFOIL_V3) where DA Toolkit's names
its own. tinfoil_v3.py (Tinfoil's V3 verifier's runner, Dec 2026) is SealedLore's, which DA Toolkit's is
byte for byte: held to both, to SealedLore's in all but its module docstring. Skipped where DA Toolkit's
(or SealedLore's) repository isn't beside this one."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1] / "src" / "daprivatecoder" / "llm"
CANONICAL = Path(__file__).resolve().parents[1].parent / "DAToolkit" / "src" / "datoolkit" / "llm"
SEALEDLORE = Path(__file__).resolve().parents[1].parent / "SealedLore" / "src" / "sealedlore" / "providers"
SHARED = ("tee.py", "private_mode.py", "dcap.py", "nras.py", "ethsig.py", "sdk_guard.py", "errors.py", "privacy.py",
          "tinfoil_direct.py", "chutes_e2ee.py", "chutes_client.py", "tinfoil_v3.py", "tee_price.py")
_PACKAGES = re.compile(r"\b(datoolkit|davibemanager|daprivatecoder)\b|\b(DATOOLKIT|DAVIBEMANAGER|DAPRIVATECODER)(?=_)")
_NAMES = re.compile(r"DA Toolkit|DA Vibe Manager|DA Private Coder")


def normalised(text: str) -> str:
    """`text` without its top-level import statements (a parenthesised one with its continuation lines),
    and with the packages' and the apps' names made one: what the copies may differ in."""
    out: list[str] = []
    open_parens = 0
    for line in text.splitlines():
        if open_parens:
            open_parens += line.count("(") - line.count(")")
            continue
        if line.startswith(("import ", "from ")):
            open_parens = line.count("(") - line.count(")")
            continue
        out.append(_NAMES.sub("APPNAME", _PACKAGES.sub("APP", line)))
    return "\n".join(out)


@pytest.mark.skipif(not CANONICAL.is_dir(), reason="DA Toolkit's repository isn't beside this one")
@pytest.mark.parametrize("name", SHARED)
def test_the_shared_code_is_da_toolkits_copy_line_for_line(name):
    ours = normalised((HERE / name).read_text(encoding="utf-8")).splitlines()
    theirs = normalised((CANONICAL / name).read_text(encoding="utf-8")).splitlines()
    if ours != theirs:
        import difflib
        diff = "\n".join(list(difflib.unified_diff(theirs, ours, "DA Toolkit", "DA Private Coder", lineterm=""))[:60])
        pytest.fail(f"llm/{name} has drifted from DA Toolkit's copy: change it there first, then copy it\n{diff}")


def test_normalising_leaves_out_only_imports_and_names():
    text = ("from __future__ import annotations\nfrom .x import (\n    a,\n    b,\n)\nimport httpx\n\n"
            "X = 'DA Toolkit'  # datoolkit\n    from .y import z\n")
    assert normalised(text) == "\nX = 'APPNAME'  # APP\n    from .y import z"


def test_an_apps_environment_variable_is_its_name_too():
    assert normalised('FOLDER_VARIABLE = "DATOOLKIT_TINFOIL_V3"') == normalised('FOLDER_VARIABLE = "DAPRIVATECODER_TINFOIL_V3"')
    assert normalised("DATOOLKITX") != normalised("DAPRIVATECODERX")


def without_module_docstring(path: Path) -> list[str]:
    """The file's lines but its module docstring: what tinfoil_v3.py's copies hold alike (DA Toolkit's test)."""
    import ast

    text = path.read_text(encoding="utf-8")
    first = ast.parse(text).body[0]
    dropped: set[int] = set()
    if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
        dropped = set(range(first.lineno, (first.end_lineno or first.lineno) + 1))
    return [line for number, line in enumerate(text.splitlines(), 1) if number not in dropped]


@pytest.mark.skipif(not SEALEDLORE.is_dir(), reason="SealedLore's repository isn't beside this one")
def test_tinfoil_v3_is_sealedlores_copy_line_for_line():
    ours, theirs = without_module_docstring(HERE / "tinfoil_v3.py"), without_module_docstring(SEALEDLORE / "tinfoil_v3.py")
    if ours != theirs:
        import difflib
        diff = "\n".join(difflib.unified_diff(theirs, ours, "SealedLore", "DA Private Coder", lineterm="", n=1))
        pytest.fail(f"tinfoil_v3.py has drifted from SealedLore's copy (change theirs first):\n{diff[:4000]}")
