from pathlib import Path

ROOT = Path(__file__).parents[1]


def test_auto_apply_page_has_live_text_search() -> None:
    index = (ROOT / "jobradar/static/index.html").read_text(encoding="utf-8")
    script = (ROOT / "jobradar/static/app.js").read_text(encoding="utf-8")

    assert 'id="aaQuery" type="search"' in index
    assert '$("#aaQuery").addEventListener("input", renderAutoApplyList)' in script
    assert "matchesAutoApplyQuery(job, query)" in script
    assert "autoApplyResult(job)" in script
    assert '$("#aaFilter").addEventListener("change", renderAutoApplyList)' in script
    assert 'job.step === "manual"' in script
    assert 'data-aa-log="${esc(job.id)}"' in script
    assert "openAutoApplyLog" in script
    assert "data-aa-retry-job" in script


def test_new_search_editor_offers_auto_apply_off_by_default() -> None:
    index = (ROOT / "jobradar/static/index.html").read_text(encoding="utf-8")
    script = (ROOT / "jobradar/static/app.js").read_text(encoding="utf-8")

    assert 'id="cAaEnabled"' in index and 'id="cAaMin"' in index and 'id="cAaLimit"' in index
    assert "const EDITOR_AA_DEFAULT = { enabled: false" in script
    assert "fillEditorAutoApply(search?.auto_apply)" in script
    # activé avant le lancement, pour que la première exécution en profite
    assert script.index("/auto-apply`, { method: \"PUT\", body: autoApply })") < script.index(
        "await launchSearch(id, autoApply?.enabled")


def _run_editor_logic(checked: bool, min_score: str, limit: str, saved: str, confirm_answer: bool) -> dict:
    """Exécute la vraie logique de l'éditeur (extraite d'app.js) dans Node, avec un DOM minimal."""
    import json
    import re
    import shutil
    import subprocess

    import pytest

    node = shutil.which("node")
    if not node:
        pytest.skip("node absent")
    script = (ROOT / "jobradar/static/app.js").read_text(encoding="utf-8")
    parts = [re.search(rf"function {name}\(.*?\n}}\n", script, re.S).group(0)
             for name in ("confirmAutoApply", "autoApplyValues", "editorAutoApplyChange")]
    parts.insert(0, re.search(r"const EDITOR_AA_DEFAULT = .*?;\n", script).group(0))
    program = f"""
      let confirmations = 0;
      const confirm = () => {{ confirmations++; return {json.dumps(confirm_answer)}; }};
      const fields = {{ "#cAaEnabled": {{ checked: {json.dumps(checked)} }}, "#cAaMin": {{ value: {json.dumps(min_score)} }},
                        "#cAaLimit": {{ value: {json.dumps(limit)} }} }};
      const $ = sel => fields[sel];
      {''.join(parts)}
      const state = {{ editing: {{ autoApply: {saved} }} }};
      let result, error = null;
      try {{ result = editorAutoApplyChange(); }} catch (e) {{ error = e.message; }}
      console.log(JSON.stringify({{ result, error, confirmations }}));
    """
    out = subprocess.run([node, "-e", program], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def test_editor_asks_confirmation_before_enabling_and_sends_nothing_when_unchanged() -> None:
    default = "EDITOR_AA_DEFAULT"
    enabled = _run_editor_logic(True, "80", "10", default, confirm_answer=True)
    assert enabled == {"result": {"enabled": True, "min_score": 80, "daily_limit": 10}, "error": None,
                       "confirmations": 1}
    # confirmation refusée : la recherche n'est pas enregistrée (false), rien n'est activé
    assert _run_editor_logic(True, "80", "10", default, confirm_answer=False)["result"] is False
    # nouvelle recherche laissée désactivée : aucun appel, aucune question
    untouched = _run_editor_logic(False, "80", "10", default, confirm_answer=True)
    assert untouched["result"] is None and untouched["confirmations"] == 0
    # recherche déjà active aux mêmes réglages : rien à changer
    same = '{"enabled": true, "min_score": 80, "daily_limit": 10}'
    assert _run_editor_logic(True, "80", "10", same, confirm_answer=True)["result"] is None
    # désactivation : pas de confirmation à demander
    off = _run_editor_logic(False, "80", "10", same, confirm_answer=False)
    assert off["result"] == {"enabled": False, "min_score": 80, "daily_limit": 10} and off["confirmations"] == 0
    assert "entier entre 1 et 50" in _run_editor_logic(True, "80", "99", default, confirm_answer=True)["error"]
