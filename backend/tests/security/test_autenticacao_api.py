"""Autenticação ponta a ponta pela API: rotas /auth, rotas protegidas e subida em produção."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api import autenticacao as mod_auth
from app.main import app

CPF = "529.982.247-25"
CPF_SEM_CONTA = "168.995.350-09"
SENHA = "girassol-azul-42"
AUDIT = "/api/v1/prescriptions/audit"
ITEM = {"itens": [{"nome_digitado": "losartana potássica 50 mg"}]}
PASTA_BACKEND = Path(__file__).resolve().parents[2]

ROTAS_PROTEGIDAS = [
    ("post", AUDIT, {"json": ITEM}),
    ("post", "/api/v1/agents/orchestrate", {"json": ITEM}),
    ("post", "/api/v1/agents/multimodal", {"data": {"pergunta_adicional": "Onde retiro?"}}),
    ("get", "/api/v1/pharmacies/nearby", {"params": {"ra": "Asa Sul"}}),
    ("get", "/api/v1/ceaf-stock", {}),
]


@pytest.fixture
def client() -> Iterator[TestClient]:
    # Um client por teste: o lifespan cria um repositório em memória novo a cada vez.
    with TestClient(app) as cliente:
        yield cliente


@pytest.fixture
def exigir_login(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    # Depende do client: o lifespan dele reconfigura a exigência ao subir.
    monkeypatch.setattr(mod_auth, "_exigida", True)


def _cadastrar(client: TestClient) -> dict[str, str]:
    r = client.post("/api/v1/auth/cadastro", json={"cpf": CPF, "senha": SENHA})
    assert r.status_code == 201, r.text
    tokens: dict[str, str] = r.json()
    return tokens


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# --- Fluxo completo -------------------------------------------------------------


def test_cadastro_login_refresh_eu_e_sair(client: TestClient) -> None:
    cadastro = _cadastrar(client)
    assert set(cadastro) == {"access_token", "refresh_token", "token_type", "expires_in"}
    assert "52998224725" not in str(cadastro)

    login = client.post("/api/v1/auth/login", json={"cpf": "52998224725", "senha": SENHA})
    assert login.status_code == 200

    eu = client.get("/api/v1/auth/eu", headers=_bearer(login.json()["access_token"]))
    assert eu.status_code == 200 and "id" in eu.json()

    novo = client.post(
        "/api/v1/auth/refresh", json={"refresh_token": login.json()["refresh_token"]}
    )
    assert novo.status_code == 200
    assert novo.json()["refresh_token"] != login.json()["refresh_token"]

    sair = client.post("/api/v1/auth/sair", json={"refresh_token": novo.json()["refresh_token"]})
    assert sair.status_code == 204
    depois = client.post(
        "/api/v1/auth/refresh", json={"refresh_token": novo.json()["refresh_token"]}
    )
    assert depois.status_code == 401


def test_cadastro_duplicado_409(client: TestClient) -> None:
    _cadastrar(client)
    r = client.post("/api/v1/auth/cadastro", json={"cpf": CPF, "senha": "outra-senha-boa"})
    assert r.status_code == 409


@pytest.mark.parametrize(
    ("cpf", "senha"), [("111.111.111-11", SENHA), (CPF, "12345678"), (CPF, "curta")]
)
def test_cadastro_com_cpf_ou_senha_invalidos_422(client: TestClient, cpf: str, senha: str) -> None:
    r = client.post("/api/v1/auth/cadastro", json={"cpf": cpf, "senha": senha})
    assert r.status_code == 422


def test_campos_extras_sao_recusados(client: TestClient) -> None:
    r = client.post("/api/v1/auth/cadastro", json={"cpf": CPF, "senha": SENHA, "admin": True})
    assert r.status_code == 422


def test_login_nao_diz_se_o_cpf_existe(client: TestClient) -> None:
    _cadastrar(client)
    senha_errada = client.post("/api/v1/auth/login", json={"cpf": CPF, "senha": "errada-123!"})
    sem_conta = client.post("/api/v1/auth/login", json={"cpf": CPF_SEM_CONTA, "senha": SENHA})
    assert senha_errada.status_code == sem_conta.status_code == 401
    assert senha_errada.json() == sem_conta.json()
    assert senha_errada.headers["WWW-Authenticate"] == "Bearer"


def test_eu_sem_token_401(client: TestClient) -> None:
    assert client.get("/api/v1/auth/eu").status_code == 401


# --- Rotas protegidas -------------------------------------------------------------


@pytest.mark.parametrize(("metodo", "rota", "kwargs"), ROTAS_PROTEGIDAS)
def test_local_sem_token_passa_como_anonimo(
    client: TestClient, metodo: str, rota: str, kwargs: dict[str, object]
) -> None:
    assert getattr(client, metodo)(rota, **kwargs).status_code == 200


@pytest.mark.parametrize(("metodo", "rota", "kwargs"), ROTAS_PROTEGIDAS)
def test_token_invalido_e_401_mesmo_no_local(
    client: TestClient, metodo: str, rota: str, kwargs: dict[str, object]
) -> None:
    r = getattr(client, metodo)(rota, headers=_bearer("nao.e.token"), **kwargs)
    assert r.status_code == 401


@pytest.mark.usefixtures("exigir_login")
@pytest.mark.parametrize(("metodo", "rota", "kwargs"), ROTAS_PROTEGIDAS)
def test_login_exigido_sem_token_401(
    client: TestClient, metodo: str, rota: str, kwargs: dict[str, object]
) -> None:
    r = getattr(client, metodo)(rota, **kwargs)
    assert r.status_code == 401
    assert r.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.usefixtures("exigir_login")
@pytest.mark.parametrize(("metodo", "rota", "kwargs"), ROTAS_PROTEGIDAS)
def test_login_exigido_com_token_200(
    client: TestClient, metodo: str, rota: str, kwargs: dict[str, object]
) -> None:
    token = _cadastrar(client)["access_token"]
    assert getattr(client, metodo)(rota, headers=_bearer(token), **kwargs).status_code == 200


@pytest.mark.usefixtures("exigir_login")
def test_rotas_publicas_continuam_abertas(client: TestClient) -> None:
    assert client.get("/health").status_code == 200
    r = client.get("/api/v1/medications/autocomplete", params={"q": "losartana"})
    assert r.status_code == 200


def test_openapi_documenta_401_e_o_esquema_bearer() -> None:
    doc = app.openapi()
    assert "HTTPBearer" in doc["components"]["securitySchemes"]
    for metodo, rota, _ in ROTAS_PROTEGIDAS:
        assert "401" in doc["paths"][rota][metodo]["responses"], rota


def test_cors_libera_o_cabecalho_authorization(client: TestClient) -> None:
    r = client.options(
        AUDIT,
        headers={
            "Origin": "http://localhost:8081",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert r.status_code == 200
    assert "authorization" in r.headers["access-control-allow-headers"].lower()


# --- Subida fora do local -----------------------------------------------------------


def test_producao_sem_banco_nem_segredos_nao_sobe() -> None:
    codigo = (
        "from fastapi.testclient import TestClient\n"
        "from app.main import app\n"
        "try:\n"
        "    with TestClient(app):\n"
        "        pass\n"
        "except RuntimeError as exc:\n"
        "    msg = str(exc)\n"
        "    assert 'APP_DATABASE_URL' in msg and 'APP_AUTH_JWT_SECRET' in msg, msg\n"
        "    assert 'APP_AUTH_CPF_PEPPER' in msg, msg\n"
        "else:\n"
        "    raise SystemExit('subiu sem configuracao')\n"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith("APP_")}
    env["APP_ENVIRONMENT"] = "producao"
    r = subprocess.run(
        [sys.executable, "-c", codigo],
        cwd=PASTA_BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert r.returncode == 0, r.stderr[-2000:]


# --- Regressões do DAST (Schemathesis) ---------------------------------------------


@pytest.mark.parametrize(
    "cabecalho", ["Basic dXNlcjpzZW5oYQ==", "Bearer", "Bearer ", "Token abc", "lixo", ""]
)
@pytest.mark.parametrize(("metodo", "rota", "kwargs"), ROTAS_PROTEGIDAS)
def test_authorization_malformado_e_401_mesmo_no_local(
    client: TestClient, metodo: str, rota: str, kwargs: dict[str, object], cabecalho: str
) -> None:
    # ST401: antes, "Basic ..." caía como anônimo e recebia 200 no modo local.
    r = getattr(client, metodo)(rota, headers={"Authorization": cabecalho}, **kwargs)
    assert r.status_code == 401


def test_422_do_cadastro_segue_o_contrato() -> None:
    # ST108: a política de CPF/senha responde `detail` em texto; o contrato aceita os dois.
    schema = app.openapi()["paths"]["/api/v1/auth/cadastro"]["post"]["responses"]["422"]
    assert schema["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ErroDTO"
    }


def test_consentimento_lgpd_auditado_no_cadastro_e_atualizacao(client: TestClient) -> None:
    # Aceite=false no cadastro nunca é gravado como consentimento válido.
    recusado = client.post(
        "/api/v1/auth/cadastro",
        json={
            "cpf": CPF,
            "senha": SENHA,
            "consentimento": {"versao_termo": "2026-12-01-v1", "aceito": False},
        },
    )
    assert recusado.status_code == 422

    # Sem token não consulta nem altera consentimento.
    assert client.get("/api/v1/auth/consentimento").status_code == 401
    assert client.put("/api/v1/auth/consentimento", json={"aceito": True}).status_code == 401

    tokens = client.post(
        "/api/v1/auth/cadastro",
        json={
            "cpf": CPF,
            "senha": SENHA,
            "consentimento": {
                "versao_termo": "2026-12-01-v1",
                "aceito": True,
                "escopo_ia_externa": False,
            },
        },
    ).json()
    headers = _bearer(tokens["access_token"])

    estado = client.get("/api/v1/auth/consentimento", headers=headers)
    assert estado.status_code == 200
    dados = estado.json()
    assert dados["registrado"] is True
    assert dados["ativo"] is True
    assert dados["versao_termo"] == "2026-12-01-v1"
    assert dados["escopo_ia_externa"] is False
    assert dados["consentido_em"] is not None
    assert dados["revogado_em"] is None

    revogado = client.put(
        "/api/v1/auth/consentimento",
        headers=headers,
        json={"versao_termo": "2026-12-01-v1", "aceito": False, "escopo_ia_externa": True},
    )
    assert revogado.status_code == 200
    rev_dados = revogado.json()
    assert rev_dados["ativo"] is False
    assert rev_dados["escopo_ia_externa"] is False
    assert rev_dados["revogado_em"] is not None

    reativado = client.put(
        "/api/v1/auth/consentimento",
        headers=headers,
        json={"versao_termo": "2026-12-01-v1", "aceito": True, "escopo_ia_externa": True},
    )
    assert reativado.status_code == 200
    assert reativado.json()["ativo"] is True
    assert reativado.json()["escopo_ia_externa"] is True
    assert reativado.json()["revogado_em"] is None


def test_options_consentimento_lista_todos_os_metodos_permitidos(client: TestClient) -> None:
    # ST205: Starlette devolvia apenas o primeiro Partial Match (Allow: GET) sem PUT.
    r = client.options("/api/v1/auth/consentimento")
    assert r.status_code == 405
    assert r.headers.get("allow") == "GET, PUT"

    preflight = client.options(
        "/api/v1/auth/consentimento",
        headers={
            "Origin": "http://localhost:8081",
            "Access-Control-Request-Method": "PUT",
        },
    )
    assert preflight.status_code == 200
    assert "PUT" in preflight.headers.get("access-control-allow-methods", "")


def test_consentimento_rejeita_boolean_permissivo(client: TestClient) -> None:
    # ST201: 0/1/strings não devem sofrer coerção para boolean no contrato LGPD.
    r_cadastro = client.post(
        "/api/v1/auth/cadastro",
        json={
            "cpf": CPF,
            "senha": SENHA,
            "consentimento": {"versao_termo": "2026-12-01-v1", "aceito": 1},
        },
    )
    assert r_cadastro.status_code == 422

    tokens = client.post("/api/v1/auth/cadastro", json={"cpf": CPF, "senha": SENHA}).json()
    headers = _bearer(tokens["access_token"])
    r_put = client.put(
        "/api/v1/auth/consentimento",
        headers=headers,
        json={"versao_termo": "2026-12-01-v1", "aceito": False, "escopo_ia_externa": 0},
    )
    assert r_put.status_code == 422


def _wav_minimo() -> bytes:
    import io
    import struct
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16_000)
        wf.writeframes(struct.pack("<hh", 2500, -2500) * 4_000)
    return buf.getvalue()


def _pdf_digital_minimo(texto: str) -> bytes:
    import io

    escapado = texto.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT\n/F1 11 Tf\n50 760 Td\n({escapado}) Tj\nET".encode("cp1252", errors="replace")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        (
            b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n"
        ),
        (
            b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
            b"/Encoding /WinAnsiEncoding >> endobj\n"
        ),
        f"5 0 obj << /Length {len(stream)} >>\nstream\n".encode("ascii")
        + stream
        + b"\nendstream\nendobj\n",
    ]
    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    offs = [0]
    for obj in objs:
        offs.append(buf.tell())
        buf.write(obj)
    xref = buf.tell()
    buf.write(f"xref\n0 {len(offs)}\n".encode("ascii"))
    buf.write(b"0000000000 65535 f \n")
    for off in offs[1:]:
        buf.write(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.write(
        f"trailer << /Size {len(offs)} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii")
    )
    return buf.getvalue()


def test_f01_consentimento_ia_externa_bloqueia_e_libera_spies_por_requisicao(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Prova zero chamadas a gerador/transcritor externos sem termo vigente e opt-in ativo."""
    from dataclasses import replace

    from app.application.multimodal import AudioTranscriberPort, AudioTranscriptionDTO
    from app.application.ports import GenerationResultDTO, GeneratorPort, RetrievalHitDTO
    from app.container import (
        ServiceContainer,
        build_multimodal_use_case,
        build_orchestrator,
        get_services,
        set_services,
    )
    from app.container import build_services as construir_base
    from app.infrastructure.llm.generator import PROMPT_VERSION_AGENTS

    # Espiões sem atributo `provedor_externo`: adaptador desconhecido falha fechado (True).
    class _SpyGeradorDesconhecido(GeneratorPort):
        prompt_version = PROMPT_VERSION_AGENTS

        def __init__(self) -> None:
            self.chamadas = 0

        def generate(
            self,
            question: str,
            evidences: tuple[RetrievalHitDTO, ...] = (),
            *,
            rag_mode: bool | None = None,
        ) -> GenerationResultDTO:
            self.chamadas += 1
            return GenerationResultDTO(
                text="Consulte os trechos oficiais no roteiro.",
                provider="spy_cloud",
                model_name="spy-model",
                grounded=True,
                latency_ms=2.0,
            )

    class _SpyTranscritorDesconhecido(AudioTranscriberPort):
        def __init__(self) -> None:
            self.chamadas = 0

        def transcrever(self, conteudo: bytes, *, formato: str) -> AudioTranscriptionDTO:
            self.chamadas += 1
            return AudioTranscriptionDTO(
                text="Quais documentos preciso para o Ecocardiograma?",
                language="pt",
                duration_seconds=1.0,
                provider="spy_stt",
                model_name="spy-stt",
                latency_ms=1.5,
            )

    base: ServiceContainer = get_services() or construir_base()
    spy_gen = _SpyGeradorDesconhecido()
    spy_stt = _SpyTranscritorDesconhecido()
    orch = build_orchestrator(base, spy_gen)
    uc = build_multimodal_use_case(base, orchestrator=orch, audio_transcriber=spy_stt)
    patched = ServiceContainer(
        medication_repo=base.medication_repo,
        chunk_repo=base.chunk_repo,
        evidence_chunk_repo=base.evidence_chunk_repo,
        tabular_matcher=base.tabular_matcher,
        hybrid_retriever=base.hybrid_retriever,
        guardrail=base.guardrail,
        audit_use_case=base.audit_use_case,
        agents=orch,
        public_context=base.public_context,
        pdf_extractor=base.pdf_extractor,
        audio_transcriber=spy_stt,
        multimodal_use_case=uc,
        pharmacy_stock_repo=base.pharmacy_stock_repo,
    )
    set_services(patched)
    try:
        pergunta = {"pergunta_adicional": "Quais documentos preciso para o Ecocardiograma?"}
        wav = _wav_minimo()
        pdf_ok = _pdf_digital_minimo("1. Losartana 50 mg - Uso oral")

        # 1. Acesso anônimo no modo local nunca dispara chamada externa.
        anon = client.post("/api/v1/agents/orchestrate", json=pergunta)
        assert anon.status_code == 200 and anon.json()["generation"]["status"] == "DETERMINISTICO"
        anon_stt = client.post(
            "/api/v1/agents/multimodal",
            files={"audio_file": ("a.wav", wav, "audio/wav")},
        )
        assert anon_stt.status_code == 200
        assert anon_stt.json()["sucesso"] is False
        assert anon_stt.json()["motivo_falha_ou_bloqueio"] == "CONSENTIMENTO_IA_EXTERNA_NECESSARIO"
        assert spy_gen.chamadas == 0 and spy_stt.chamadas == 0

        # 2. Token inválido falha com 401 e zero chamadas externas.
        invalido = client.post(
            "/api/v1/agents/orchestrate",
            headers=_bearer("token.invalido.aqui"),
            json=pergunta,
        )
        assert invalido.status_code == 401
        assert spy_gen.chamadas == 0 and spy_stt.chamadas == 0

        # 3. Cadastro sem consentimento (ausente): zero chamadas em texto, PDF e voz.
        t_sem = client.post("/api/v1/auth/cadastro", json={"cpf": CPF, "senha": SENHA}).json()
        h_sem = _bearer(t_sem["access_token"])
        assert (
            client.post("/api/v1/agents/orchestrate", headers=h_sem, json=pergunta).json()[
                "generation"
            ]["status"]
            == "DETERMINISTICO"
        )
        assert (
            client.post(
                "/api/v1/agents/multimodal",
                headers=h_sem,
                files={"pdf_file": ("r.pdf", pdf_ok, "application/pdf")},
                data={"pergunta_adicional": "Onde retiro losartana?"},
            ).json()["resultado_agentes"]["generation"]["status"]
            == "DETERMINISTICO"
        )
        # Entrada mista (PDF + áudio): não ignora áudio silenciosamente, bloqueia explícito.
        misto_bloqueado = client.post(
            "/api/v1/agents/multimodal",
            headers=h_sem,
            files={
                "pdf_file": ("r.pdf", pdf_ok, "application/pdf"),
                "audio_file": ("a.wav", wav, "audio/wav"),
            },
        )
        assert misto_bloqueado.status_code == 200
        assert misto_bloqueado.json()["sucesso"] is False
        assert (
            misto_bloqueado.json()["motivo_falha_ou_bloqueio"]
            == "CONSENTIMENTO_IA_EXTERNA_NECESSARIO"
        )
        assert spy_gen.chamadas == 0 and spy_stt.chamadas == 0

        # 4. Termo não vigente é rejeitado em POST /cadastro e PUT /consentimento.
        assert (
            client.post(
                "/api/v1/auth/cadastro",
                json={
                    "cpf": CPF_SEM_CONTA,
                    "senha": SENHA,
                    "consentimento": {
                        "versao_termo": "2025-01-01-v0",
                        "aceito": True,
                        "escopo_ia_externa": True,
                    },
                },
            ).status_code
            == 422
        )
        assert (
            client.put(
                "/api/v1/auth/consentimento",
                headers=h_sem,
                json={"versao_termo": "2099-01-01-v9", "aceito": True, "escopo_ia_externa": True},
            ).status_code
            == 422
        )

        # Usuário A aceita com opt-in True; Usuário B aceita com escopo_ia_externa=False.
        assert (
            client.put(
                "/api/v1/auth/consentimento",
                headers=h_sem,
                json={
                    "versao_termo": "2026-12-01-v1",
                    "aceito": True,
                    "escopo_ia_externa": True,
                },
            ).status_code
            == 200
        )
        t_b = client.post(
            "/api/v1/auth/cadastro",
            json={
                "cpf": CPF_SEM_CONTA,
                "senha": SENHA,
                "consentimento": {
                    "versao_termo": "2026-12-01-v1",
                    "aceito": True,
                    "escopo_ia_externa": False,
                },
            },
        ).json()
        h_b = _bearer(t_b["access_token"])

        # 5. Usuários A/B intercalados na mesma instância: B bloqueado (0), A autorizado (executa).
        assert (
            client.post("/api/v1/agents/orchestrate", headers=h_b, json=pergunta).json()[
                "generation"
            ]["status"]
            == "DETERMINISTICO"
        )
        assert spy_gen.chamadas == 0

        resp_a = client.post("/api/v1/agents/orchestrate", headers=h_sem, json=pergunta).json()
        assert resp_a["generation"]["status"] == "GERADO"
        assert spy_gen.chamadas == 1

        resp_a_pdf = client.post(
            "/api/v1/agents/multimodal",
            headers=h_sem,
            files={"pdf_file": ("r.pdf", pdf_ok, "application/pdf")},
            data={"pergunta_adicional": "Quais documentos preciso para o Ecocardiograma?"},
        ).json()
        assert resp_a_pdf["resultado_agentes"]["generation"]["status"] == "GERADO"
        assert spy_gen.chamadas == 2

        resp_a_stt = client.post(
            "/api/v1/agents/multimodal",
            headers=h_sem,
            files={"audio_file": ("a.wav", wav, "audio/wav")},
        ).json()
        assert resp_a_stt["sucesso"] is True
        assert resp_a_stt["resultado_agentes"]["generation"]["status"] == "GERADO"
        assert spy_stt.chamadas == 1
        assert spy_gen.chamadas == 3

        assert (
            client.post("/api/v1/agents/orchestrate", headers=h_b, json=pergunta).json()[
                "generation"
            ]["status"]
            == "DETERMINISTICO"
        )
        assert spy_gen.chamadas == 3 and spy_stt.chamadas == 1

        # 6. Revogação bloqueia imediatamente chamadas futuras do Usuário A.
        rev = client.put(
            "/api/v1/auth/consentimento",
            headers=h_sem,
            json={"versao_termo": "2026-12-01-v1", "aceito": False, "escopo_ia_externa": True},
        )
        assert rev.status_code == 200 and rev.json()["ativo"] is False
        assert (
            client.post("/api/v1/agents/orchestrate", headers=h_sem, json=pergunta).json()[
                "generation"
            ]["status"]
            == "DETERMINISTICO"
        )
        stt_rev = client.post(
            "/api/v1/agents/multimodal",
            headers=h_sem,
            files={"audio_file": ("a.wav", wav, "audio/wav")},
        ).json()
        assert stt_rev["motivo_falha_ou_bloqueio"] == "CONSENTIMENTO_IA_EXTERNA_NECESSARIO"
        assert spy_gen.chamadas == 3 and spy_stt.chamadas == 1

        # 7. Versão antiga no banco: GET mostra termo_vigente=False e bloqueia IA,
        # mantendo a revogação disponível.
        servico = mod_auth.obter_servico()
        uid_a = servico.validar_access(t_sem["access_token"])
        repo = servico.repo
        atual_a = repo.buscar_por_id(uid_a)
        assert atual_a is not None
        repo.registrar_consentimento(
            uid_a,
            termo_versao="2025-01-01-v0",
            consentido_em=atual_a.criado_em,
            consentimento_ia=True,
            revogado_em=None,
        )
        estado_antigo = client.get("/api/v1/auth/consentimento", headers=h_sem).json()
        assert estado_antigo["registrado"] is True
        assert estado_antigo["termo_vigente"] is False
        assert estado_antigo["ativo"] is False
        assert estado_antigo["escopo_ia_externa"] is False
        assert (
            client.post("/api/v1/agents/orchestrate", headers=h_sem, json=pergunta).json()[
                "generation"
            ]["status"]
            == "DETERMINISTICO"
        )
        assert spy_gen.chamadas == 3
        assert (
            client.put(
                "/api/v1/auth/consentimento",
                headers=h_sem,
                json={"versao_termo": "2025-01-01-v0", "aceito": False, "escopo_ia_externa": False},
            ).status_code
            == 200
        )

        # 8. Falha do repositório ao ler consentimento falha fechado (0 chamadas).
        def falha_db(_uid: object) -> None:
            raise RuntimeError("banco indisponível")

        with monkeypatch.context() as mp:
            mp.setattr(repo, "buscar_por_id", falha_db)
            assert (
                client.post("/api/v1/agents/orchestrate", headers=h_sem, json=pergunta).json()[
                    "generation"
                ]["status"]
                == "DETERMINISTICO"
            )
            stt_db = client.post(
                "/api/v1/agents/multimodal",
                headers=h_sem,
                files={"audio_file": ("a.wav", wav, "audio/wav")},
            ).json()
            assert stt_db["motivo_falha_ou_bloqueio"] == "CONSENTIMENTO_IA_EXTERNA_NECESSARIO"
            assert spy_gen.chamadas == 3 and spy_stt.chamadas == 1

        # 9. Conta removida com JWT sintaticamente válido recebe 401 e 0 chamadas.
        assert replace(atual_a).id == uid_a
        if hasattr(repo, "_usuarios"):
            repo._usuarios.pop(uid_a, None)
            assert (
                client.post("/api/v1/agents/orchestrate", headers=h_sem, json=pergunta).status_code
                == 401
            )
            assert spy_gen.chamadas == 3
    finally:
        set_services(base)
