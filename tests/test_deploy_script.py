from pathlib import Path

DEPLOY_SH = Path(__file__).resolve().parent.parent / "deploy" / "deploy.sh"


def test_deploy_script_survives_systemd_run():
    # deploy/sapko-deploy passes deploy.sh to systemd-run as an argument. systemd replaces
    # brace-form variables there with its own environment (empty), and turns "$$" into "$",
    # so bash would run a different script: "${COMPOSE[@]}" became "" and every deploy failed.
    lines = DEPLOY_SH.read_text(encoding="utf-8").splitlines()
    bad = [f"{n}: {line}" for n, line in enumerate(lines, 1) if "${" in line or "$$" in line]
    assert not bad, "systemd-run would rewrite these lines of deploy.sh:\n" + "\n".join(bad)
