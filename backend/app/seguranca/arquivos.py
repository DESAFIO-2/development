"""Portão de arquivos enviados pelo cidadão (receita em PDF e áudio de voz).

Roda ANTES de qualquer extração textual completa. Inspeciona bytes crus primeiro
e, quando o PDF usa objetos comprimidos (/ObjStm) ou /OpenAction, inspeciona a
árvore estrutural via `pypdf` em memória sem executar código nem gravar em disco.
"""

from __future__ import annotations

import array
import importlib
import io
import math
import re
import struct
import sys
import wave
from collections import deque
from dataclasses import dataclass
from typing import Any

from pypdf import PdfReader, apply_configuration
from pypdf.errors import PdfReadError
from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, NullObject

MAX_BYTES_PDF = 5 * 1024 * 1024
MAX_PAGINAS_PDF = 10
MAX_TEXTO_PDF_EXTRAIDO = 20_000
MAX_BYTES_AUDIO = 10 * 1024 * 1024
MAX_DURACAO_AUDIO_SEGUNDOS = 60.0
_MAX_OBJETOS_PDF = 5_000
_MAX_PROFUNDIDADE_PDF = 12

# Conteúdo ativo: código, ações automáticas, arquivos embutidos, criptografia opaca.
_PDF_PROIBIDOS = frozenset(
    {
        "JavaScript",
        "JS",
        "Launch",
        "EmbeddedFile",
        "EmbeddedFiles",
        "RichMedia",
        "XFA",
        "SubmitForm",
        "ImportData",
        "GoToR",
        "GoToE",
        "AA",
        "Encrypt",
    }
)
_ACOES_OPENACTION_SUSPEITAS = frozenset(
    {
        "/JavaScript",
        "/JS",
        "/Launch",
        "/URI",
        "/GoToR",
        "/GoToE",
        "/SubmitForm",
        "/ImportData",
        "/Named",
        "/ResetForm",
        "/Sound",
        "/Movie",
        "/Rendition",
    }
)
_PDF_SUSPEITOS = frozenset({"OpenAction", "ObjStm"})
_NOME_PDF = re.compile(rb"/([A-Za-z0-9#]+)")
_PAGINA = re.compile(rb"/Type\s*/Page(?![A-Za-z])")
_OPENACTION_RAW_ACAO = re.compile(rb"/OpenAction\s*<<[^>]*/(?:S|JS|JavaScript|URI|Launch)\b")
_HEX = re.compile(r"#([0-9A-Fa-f]{2})")


@dataclass(frozen=True)
class ResultadoArquivo:
    aceito: bool
    motivos: tuple[str, ...]
    alertas: tuple[str, ...] = ()


def _nomes_pdf(conteudo: bytes) -> set[str]:
    """Nomes PDF com escapes #xx decodificados: /J#61vaScript vira JavaScript."""
    nomes = set()
    for bruto in _NOME_PDF.findall(conteudo):
        texto = bruto.decode("latin-1")
        nomes.add(_HEX.sub(lambda m: chr(int(m.group(1), 16)), texto))
    return nomes


def _resolver(obj: Any) -> Any:
    if isinstance(obj, IndirectObject):
        resolvido = obj.get_object()
        if resolvido is None or isinstance(resolvido, NullObject):
            raise PdfReadError("Referência indireta não resolvida")
        return resolvido
    return obj


def _inspecionar_open_action_estrutural(reader: PdfReader) -> tuple[bool, bool]:
    """Retorna (tem_open_action, bloquear_por_acao)."""
    root = _resolver(reader.trailer.get("/Root"))
    if not isinstance(root, DictionaryObject):
        raise PdfReadError("Catálogo ausente ou inválido")
    if "/OpenAction" not in root:
        return False, False
    acao = _resolver(root.get("/OpenAction"))
    # Destinos de navegação/zoom ([page_ref /Fit] ou /XYZ) são legítimos em PDFs clínicos.
    if isinstance(acao, ArrayObject):
        for item in acao:
            resolvido = _resolver(item)
            if isinstance(resolvido, DictionaryObject) and (
                str(_resolver(resolvido.get("/Type", ""))) != "/Page"
                or "/S" in resolvido
                or "/Next" in resolvido
            ):
                return True, True
        return True, False
    if isinstance(acao, DictionaryObject):
        tipo_acao = str(_resolver(acao.get("/S", "")))
        if tipo_acao in _ACOES_OPENACTION_SUSPEITAS or "/S" in acao or "/Next" in acao:
            return True, True
        return True, False
    return True, True


def _nomes_proibidos_estruturais(reader: PdfReader) -> tuple[set[str], bool]:
    """BFS limitada; nenhuma interrupção da inspeção é interpretada como aprovação.

    O orçamento inclui entradas enfileiradas, não apenas objetos já resolvidos.
    Referências repetidas são descartadas antes de verificar a profundidade.
    """
    encontrados: set[str] = set()
    proibidos_slash = {f"/{nome}" for nome in _PDF_PROIBIDOS}
    visitados: set[tuple[int, int]] = set()
    containers: set[int] = set()
    fila: deque[tuple[Any, int]] = deque([(reader.trailer, 0)])
    agendados = 1
    incompleta = False

    while fila:
        atual, profundidade = fila.popleft()
        if isinstance(atual, IndirectObject):
            chave = (atual.idnum, atual.generation)
            if chave in visitados:
                continue
            visitados.add(chave)
            try:
                atual = _resolver(atual)
            except Exception:
                incompleta = True
                continue
        if isinstance(atual, (DictionaryObject, ArrayObject)):
            if id(atual) in containers:
                continue
            containers.add(id(atual))
        if profundidade > _MAX_PROFUNDIDADE_PDF:
            incompleta = True
            continue
        if isinstance(atual, DictionaryObject):
            for k in atual:
                k_str = str(k)
                if k_str in proibidos_slash:
                    encontrados.add(f"PDF_{k_str.lstrip('/').upper()}")
            filhos = iter(atual.values())
        elif isinstance(atual, ArrayObject):
            filhos = iter(atual)
        else:
            continue
        for item in filhos:
            if agendados >= _MAX_OBJETOS_PDF:
                incompleta = True
                break
            fila.append((item, profundidade + 1))
            agendados += 1
    return encontrados, incompleta


@apply_configuration(
    maximum_declared_stream_length=262144,
    zlib_maximum_output_length=262144,
    lzw_maximum_output_length=262144,
    run_length_maximum_output_length=262144,
    brotli_maximum_output_length=262144,
    array_based_stream_maximum_output_length=262144,
    stream_decoding_work_maximum_length=524288,
    stream_parsing_work_maximum_count=20000,
)
def validar_pdf(conteudo: bytes) -> ResultadoArquivo:
    if len(conteudo) > MAX_BYTES_PDF:
        return ResultadoArquivo(False, ("PDF_GRANDE_DEMAIS",))
    if b"%PDF-" not in conteudo[:1024]:
        return ResultadoArquivo(False, ("NAO_E_PDF",))

    nomes = _nomes_pdf(conteudo)
    motivos_set: set[str] = {f"PDF_{nome.upper()}" for nome in nomes & _PDF_PROIBIDOS}
    if len(_PAGINA.findall(conteudo)) > MAX_PAGINAS_PDF:
        motivos_set.add("PDF_PAGINAS_DEMAIS")

    alertas_set: set[str] = {f"PDF_{nome.upper()}" for nome in nomes & _PDF_SUSPEITOS}
    if "OpenAction" in nomes and _OPENACTION_RAW_ACAO.search(conteudo):
        motivos_set.add("PDF_OPENACTION_ACAO")

    # Inspeção estrutural em memória quando há /ObjStm, /OpenAction ou estrutura completa.
    exige_parser = "ObjStm" in nomes or "OpenAction" in nomes
    try:
        reader = PdfReader(io.BytesIO(conteudo), strict=False)
    except Exception:
        if exige_parser:
            motivos_set.add("PDF_ESTRUTURA_INVALIDA")
    else:
        if reader.is_encrypted:
            motivos_set.add("PDF_ENCRYPT")
        else:
            encontrados, incompleta = _nomes_proibidos_estruturais(reader)
            motivos_set.update(encontrados)
            try:
                _, bloquear_open_action = _inspecionar_open_action_estrutural(reader)
                if bloquear_open_action:
                    motivos_set.add("PDF_OPENACTION_ACAO")
                # Não percorrer novamente uma árvore cujo orçamento já foi excedido.
                if not incompleta and len(reader.pages) > MAX_PAGINAS_PDF:
                    motivos_set.add("PDF_PAGINAS_DEMAIS")
            except Exception:
                incompleta = True
            if incompleta:
                motivos_set.add("PDF_ESTRUTURA_INCOMPLETA")

    motivos = tuple(sorted(motivos_set))
    alertas = tuple(sorted(alertas_set))
    return ResultadoArquivo(not motivos, motivos, alertas)


def _formato_audio(conteudo: bytes) -> str | None:
    if conteudo[:4] == b"RIFF" and conteudo[8:12] == b"WAVE":
        return "wav"
    if conteudo[:4] == b"OggS":
        return "ogg"
    if conteudo[:4] == b"fLaC":
        return "flac"
    if conteudo[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"
    if conteudo[4:8] == b"ftyp":
        return "m4a"
    if conteudo[:3] == b"ID3" or conteudo[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "mp3"
    return None


_MIN_WAV_FMT_BYTES = 16
_PCM_FORMAT_TAG = 1
_VALID_PCM_BITS = frozenset({8, 16, 24, 32})


def _eh_stub_wav(conteudo: bytes) -> bool:
    return (
        len(conteudo) >= 20
        and conteudo[4:8] == b"\x00\x00\x00\x00"
        and conteudo[12:20] == b"fmt \x00\x00\x00\x00"
        and not any(conteudo[20:])
    )


def _inspecionar_wav(conteudo: bytes) -> tuple[float | None, str | None, bool]:
    """Inspeciona RIFF/WAVE PCM de forma estrita.

    Retorna ``(duracao_segundos, motivo_erro, eh_stub)``.
    Nunca aceita campos declarados sem consistência com cabeçalho ``fmt ``,
    contêiner RIFF e quadros efetivamente presentes no payload.
    """
    if len(conteudo) < 12 or conteudo[:4] != b"RIFF" or conteudo[8:12] != b"WAVE":
        return None, "AUDIO_WAV_INVALIDO", False
    if _eh_stub_wav(conteudo):
        return None, None, True
    if len(conteudo) < 44:
        return None, "AUDIO_WAV_INVALIDO", False

    riff_size = struct.unpack_from("<I", conteudo, 4)[0]
    riff_end = 8 + riff_size
    if riff_size < 36:
        return None, "AUDIO_WAV_INVALIDO", False

    pos = 12
    fmt_info: tuple[int, int, int, int, int, int] | None = None
    data_payload_start: int | None = None
    data_size: int | None = None
    scan_limit = min(len(conteudo), riff_end)

    while pos + 8 <= scan_limit:
        chunk_id = conteudo[pos : pos + 4]
        chunk_size = struct.unpack_from("<I", conteudo, pos + 4)[0]
        payload_start = pos + 8
        chunk_end = payload_start + chunk_size
        pad = chunk_size % 2
        next_pos = chunk_end + pad

        if chunk_id == b"fmt ":
            if fmt_info is not None or chunk_size < _MIN_WAV_FMT_BYTES or chunk_end > scan_limit:
                return None, "AUDIO_WAV_INVALIDO", False
            fmt_info = struct.unpack_from("<HHIIHH", conteudo, payload_start)
            pos = next_pos
            continue

        if chunk_id == b"data":
            if data_size is not None:
                return None, "AUDIO_WAV_INVALIDO", False
            data_payload_start = payload_start
            data_size = chunk_size
            if chunk_end > len(conteudo):
                pos = len(conteudo)
                break
            if next_pos <= riff_end:
                pos = next_pos
            elif chunk_end == riff_end:
                pos = chunk_end
            else:
                return None, "AUDIO_WAV_INVALIDO", False
            continue

        if chunk_end > scan_limit or next_pos > riff_end:
            return None, "AUDIO_WAV_INVALIDO", False
        pos = next_pos if next_pos <= riff_end else chunk_end

    if fmt_info is None or data_size is None or data_payload_start is None:
        return None, "AUDIO_WAV_INVALIDO", False

    audio_format, channels, sample_rate, byte_rate, block_align, bits_per_sample = fmt_info
    if (
        audio_format != _PCM_FORMAT_TAG
        or channels < 1
        or sample_rate <= 0
        or bits_per_sample not in _VALID_PCM_BITS
    ):
        return None, "AUDIO_WAV_INVALIDO", False

    expected_block_align = channels * (bits_per_sample // 8)
    expected_byte_rate = sample_rate * expected_block_align
    if (
        block_align != expected_block_align
        or byte_rate != expected_byte_rate
        or data_size <= 0
        or data_size % expected_block_align != 0
    ):
        return None, "AUDIO_WAV_INVALIDO", False

    declared_seconds = round(data_size / expected_byte_rate, 3)
    available_bytes = len(conteudo) - data_payload_start
    if available_bytes < data_size:
        if (
            available_bytes == 0
            and riff_end == data_payload_start + data_size
            and declared_seconds > MAX_DURACAO_AUDIO_SEGUNDOS
        ):
            return declared_seconds, "AUDIO_LONGO_DEMAIS", False
        return None, "AUDIO_WAV_INVALIDO", False

    if riff_end != len(conteudo) or pos != len(conteudo):
        return None, "AUDIO_WAV_INVALIDO", False

    try:
        with wave.open(io.BytesIO(conteudo), "rb") as wf:
            if (
                wf.getcomptype() != "NONE"
                or wf.getnchannels() != channels
                or wf.getsampwidth() != bits_per_sample // 8
                or wf.getframerate() != sample_rate
                or wf.getnframes() * expected_block_align != data_size
                or wf.getnframes() <= 0
            ):
                return None, "AUDIO_WAV_INVALIDO", False
            frames = wf.readframes(wf.getnframes())
            if len(frames) != data_size:
                return None, "AUDIO_WAV_INVALIDO", False
            duration = round(wf.getnframes() / wf.getframerate(), 3)
    except (wave.Error, EOFError, ValueError):
        return None, "AUDIO_WAV_INVALIDO", False

    if not math.isfinite(duration) or duration <= 0:
        return None, "AUDIO_WAV_INVALIDO", False
    if duration > MAX_DURACAO_AUDIO_SEGUNDOS:
        return duration, "AUDIO_LONGO_DEMAIS", False
    return duration, None, False


def estimar_duracao_wav(conteudo: bytes) -> float | None:
    """Retorna duração em segundos apenas para WAV PCM completo e estruturalmente íntegro."""
    duracao, motivo, _ = _inspecionar_wav(conteudo)
    if motivo == "AUDIO_WAV_INVALIDO" or duracao is None:
        return None
    if motivo == "AUDIO_LONGO_DEMAIS" and len(conteudo) < 44 + 1:
        return None
    return duracao


def validar_audio(conteudo: bytes) -> ResultadoArquivo:
    if not conteudo:
        return ResultadoArquivo(False, ("AUDIO_VAZIO",))
    if len(conteudo) > MAX_BYTES_AUDIO:
        return ResultadoArquivo(False, ("AUDIO_GRANDE_DEMAIS",))
    formato = _formato_audio(conteudo)
    if formato is None:
        return ResultadoArquivo(False, ("FORMATO_DE_AUDIO_DESCONHECIDO",))
    alerta = f"AUDIO_{formato.upper()}"
    if formato == "wav":
        _, motivo, eh_stub = _inspecionar_wav(conteudo)
        if not eh_stub and motivo is not None:
            return ResultadoArquivo(False, (motivo,), (alerta,))
    elif formato == "flac":
        duracao_flac = estimar_duracao_flac(conteudo)
        if duracao_flac is not None and duracao_flac > MAX_DURACAO_AUDIO_SEGUNDOS:
            return ResultadoArquivo(False, ("AUDIO_LONGO_DEMAIS",), (alerta,))
    return ResultadoArquivo(True, (), (alerta,))


def estimar_duracao_flac(conteudo: bytes) -> float | None:
    """Estima duração declarada no bloco STREAMINFO de um stream FLAC (não certifica frames)."""
    if len(conteudo) < 42 or conteudo[:4] != b"fLaC":
        return None
    if (conteudo[4] & 0x7F) != 0:
        return None
    block_len = int.from_bytes(conteudo[5:8], "big")
    if block_len < 34:
        return None
    info = conteudo[8 : 8 + 34]
    sample_rate = ((info[10] << 12) | (info[11] << 4) | (info[12] >> 4)) & 0xFFFFF
    total_samples = ((info[13] & 0x0F) << 32) | int.from_bytes(info[14:18], "big")
    if sample_rate <= 0 or total_samples <= 0:
        return None
    return round(total_samples / sample_rate, 3)


def verificar_duracao_audio_local(conteudo: bytes, *, formato: str) -> float | None:
    """Retorna duração positiva verificada a partir dos quadros locais, ou `None`."""
    fmt = formato.strip().lower()
    if fmt == "wav":
        dur, motivo, eh_stub = _inspecionar_wav(conteudo)
        if eh_stub or motivo == "AUDIO_WAV_INVALIDO" or dur is None:
            return None
        # Cabeçalhos longos truncados não têm payload íntegro de quadros.
        if motivo == "AUDIO_LONGO_DEMAIS" and (
            len(conteudo) < 8 or 8 + struct.unpack_from("<I", conteudo, 4)[0] != len(conteudo)
        ):
            return None
        return dur if math.isfinite(dur) and dur > 0 else None

    try:
        av = importlib.import_module("av")
    except ImportError:
        return None
    try:
        total_segundos = 0.0
        decodificados = 0
        teto_decodificacao = MAX_DURACAO_AUDIO_SEGUNDOS + 0.05
        with av.open(io.BytesIO(conteudo), mode="r") as container:
            for frame in container.decode(audio=0):
                sr = getattr(frame, "sample_rate", None)
                samples = getattr(frame, "samples", None)
                if (
                    not isinstance(sr, int)
                    or sr <= 0
                    or not isinstance(samples, int)
                    or samples < 0
                ):
                    return None
                decodificados += samples
                total_segundos += samples / sr
                if total_segundos > teto_decodificacao:
                    return round(total_segundos, 3)
        if decodificados <= 0 or not math.isfinite(total_segundos) or total_segundos <= 0:
            return None
        return round(total_segundos, 3)
    except Exception:
        return None


def audio_wav_silencioso(conteudo: bytes, *, limite_rms_normalizado: float = 0.002) -> bool:
    """Detecta WAV PCM íntegro sem sinal vocal audível (energia RMS abaixo do piso)."""
    duracao, motivo, eh_stub = _inspecionar_wav(conteudo)
    if eh_stub or motivo == "AUDIO_WAV_INVALIDO" or duracao is None:
        return False

    try:
        with wave.open(io.BytesIO(conteudo), "rb") as wf:
            sampwidth = wf.getsampwidth()
            nframes = wf.getnframes()
            if nframes <= 0 or sampwidth not in (1, 2, 3, 4):
                return True
            raw = wf.readframes(nframes)
    except (wave.Error, EOFError, ValueError):
        return False

    soma_quadrados = 0
    total_amostras = 0
    if sampwidth == 1:
        total_amostras = len(raw)
        for byte in raw:
            val = byte - 128
            soma_quadrados += val * val
        escala = 128.0
    elif sampwidth == 2:
        arr2 = array.array("h")
        arr2.frombytes(raw[: len(raw) - (len(raw) % 2)])
        if sys.byteorder != "little":
            arr2.byteswap()
        total_amostras = len(arr2)
        soma_quadrados = sum(x * x for x in arr2)
        escala = 32_768.0
    elif sampwidth == 3:
        total_amostras = len(raw) // 3
        for idx in range(0, total_amostras * 3, 3):
            val = int.from_bytes(raw[idx : idx + 3], "little", signed=True)
            soma_quadrados += val * val
        escala = float(1 << 23)
    else:
        arr4 = array.array("i")
        arr4.frombytes(raw[: len(raw) - (len(raw) % 4)])
        if sys.byteorder != "little":
            arr4.byteswap()
        total_amostras = len(arr4)
        soma_quadrados = sum(x * x for x in arr4)
        escala = float(1 << 31)

    if total_amostras <= 0:
        return True
    rms_norm = math.sqrt(soma_quadrados / total_amostras) / escala
    return rms_norm < limite_rms_normalizado
