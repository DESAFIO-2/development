"""Aviso na subida quando o rate limit pode virar global atrás de proxy (auditoria A26)."""

from __future__ import annotations

import pytest

from app.api.protecao import avisar_proxy_nao_configurado


@pytest.mark.parametrize("valor", [None, "", "127.0.0.1", "  127.0.0.1 "])
def test_avisa_fora_do_local_com_proxy_no_padrao(
    valor: str | None, caplog: pytest.LogCaptureFixture
) -> None:
    env = {} if valor is None else {"FORWARDED_ALLOW_IPS": valor}
    assert avisar_proxy_nao_configurado(ambiente_local=False, rate_limit_ligado=True, env=env)
    assert "FORWARDED_ALLOW_IPS" in caplog.text


@pytest.mark.parametrize(
    ("local", "rate_limit", "env"),
    [
        (True, True, {}),
        (False, False, {}),
        (False, True, {"FORWARDED_ALLOW_IPS": "10.0.0.5"}),
    ],
)
def test_nao_avisa_quando_nao_ha_risco(local: bool, rate_limit: bool, env: dict[str, str]) -> None:
    assert not avisar_proxy_nao_configurado(
        ambiente_local=local, rate_limit_ligado=rate_limit, env=env
    )
