/**
 * Interpreta a leitura de uma receita em PDF feita pela API (`POST /api/v1/agents/multimodal`).
 *
 * Só PDF digital (com texto): o ADR 0002 proíbe OCR de foto de receita. A API mascara
 * dados pessoais (paciente, médico, CRM, CPF) antes de analisar, por isso a leitura
 * sugere apenas os remédios; datas, médico e CRM continuam digitados pela pessoa.
 */
import type { ExtractedCandidateItem, MultimodalResponse } from '@/services/api';

/** Limite do portão de arquivos do backend (ADR 0008). */
export const LIMITE_PDF_BYTES = 5 * 1024 * 1024;

export type OpcaoRemedio = {
  /** Texto que vai para o campo "Remédio" da receita. */
  rotulo: string;
  /** Por que a pessoa precisa conferir; ausente quando o catálogo reconheceu exatamente. */
  aviso?: string;
  /** Marcada por padrão só quando o catálogo do SUS reconheceu a apresentação exata. */
  sugerida: boolean;
};

/** "LOSARTANA POTÁSSICA" -> "Losartana Potássica". */
export function capitalizar(texto: string): string {
  return texto
    .toLowerCase()
    .replace(/(^|\s)(\p{L})/gu, (_, espaco: string, letra: string) => espaco + letra.toUpperCase());
}

function rotuloDoCatalogo(c: ExtractedCandidateItem): string | null {
  if (!c.dcb_sugerido) return null;
  return [capitalizar(c.dcb_sugerido), c.concentracao_sugerida ?? ''].join(' ').trim();
}

/** Converte os candidatos da API em opções para a pessoa marcar, sem repetir remédio. */
export function opcoesDaLeitura(resp: MultimodalResponse): OpcaoRemedio[] {
  const opcoes: OpcaoRemedio[] = [];
  const vistos = new Set<string>();
  const incluir = (opcao: OpcaoRemedio) => {
    const chave = opcao.rotulo.toLocaleLowerCase('pt-BR');
    if (!opcao.rotulo || vistos.has(chave)) return;
    vistos.add(chave);
    opcoes.push(opcao);
  };

  for (const c of resp.candidatos_extraidos) {
    if (c.origem_canal !== 'pdf') continue;
    const rotulo = rotuloDoCatalogo(c);
    switch (c.status_resolucao) {
      case 'EXATO_CATALOGO':
        if (rotulo) incluir({ rotulo, sugerida: true });
        break;
      case 'SUGESTAO_ORTOGRAFICA':
        if (rotulo) incluir({ rotulo, sugerida: false, aviso: `Na receita está "${c.texto_origem}". Confira o nome.` });
        break;
      case 'AMBIGUO_REQUER_CONFIRMACAO':
        // A API não chuta a apresentação: cada opção do catálogo vira uma escolha.
        for (const alternativa of c.opcoes_autocomplete) {
          incluir({ rotulo: alternativa, sugerida: false, aviso: 'Há mais de uma apresentação. Marque a da receita.' });
        }
        if (!c.opcoes_autocomplete.length && rotulo) {
          incluir({ rotulo, sugerida: false, aviso: 'Confira dose e forma na receita.' });
        }
        break;
      case 'NAO_IDENTIFICADO':
        incluir({
          rotulo: c.texto_origem.trim(),
          sugerida: false,
          aviso: 'Não achamos este nome na lista do SUS. Confira antes de guardar.',
        });
        break;
    }
  }
  return opcoes;
}

const MENSAGENS_PDF: Record<string, string> = {
  PDF_SEM_TEXTO_DIGITAL:
    'Este PDF parece ser uma foto ou digitalização. Só conseguimos ler a receita digital, a que sai do sistema do médico. Digite os dados abaixo.',
  PDF_GRANDE_DEMAIS: 'O arquivo passa de 5 MB. Envie a receita digital original ou digite os dados abaixo.',
  PDF_PAGINAS_DEMAIS: 'A receita tem mais de 10 páginas. Digite os dados abaixo.',
  PDF_ENCRYPT: 'O PDF está protegido por senha. Abra a receita no app de origem ou digite os dados abaixo.',
  PDF_TEXTO_TRUNCADO: 'O texto do PDF é longo demais para ler com segurança. Digite os dados abaixo.',
};

const MENSAGEM_PDF_GENERICA = 'Não conseguimos abrir este PDF com segurança. Digite os dados abaixo.';

/**
 * Aviso a mostrar no topo do resultado, mesmo quando há remédios para marcar.
 * Motivos de arquivo têm texto próprio. Um bloqueio do guardrail (por exemplo, emergência
 * com orientação do SAMU 192) mostra a orientação que a própria API já validou, sem
 * reescrevê-la: ela não pode ficar escondida atrás da lista de remédios.
 */
export function avisoDaLeitura(resp: MultimodalResponse): string | null {
  const motivo = resp.motivo_falha_ou_bloqueio;
  if (!motivo) return null;
  if (MENSAGENS_PDF[motivo]) return MENSAGENS_PDF[motivo];
  if (motivo === 'BLOQUEADO') {
    const orientacao = resp.resultado_agentes?.card.resumo_acolhedor?.trim();
    if (orientacao) return orientacao;
  }
  if (resp.mensagem_orientacao?.trim()) return resp.mensagem_orientacao.trim();
  return motivo.startsWith('PDF_') ? MENSAGEM_PDF_GENERICA : null;
}

/** Resultado da leitura pronto para a tela: aviso (se houver) e remédios para marcar. */
export function interpretarLeitura(resp: MultimodalResponse): { aviso: string | null; opcoes: OpcaoRemedio[] } {
  const opcoes = opcoesDaLeitura(resp);
  const aviso = avisoDaLeitura(resp);
  if (!opcoes.length && !aviso) {
    return { aviso: 'Não achamos nomes de remédio neste PDF. Digite os dados abaixo.', opcoes };
  }
  return { aviso, opcoes };
}

/** Mensagem para erro de rede/HTTP ao enviar o PDF. */
export function mensagemErroEnvio(status: number | null): string {
  if (status === 413) return MENSAGENS_PDF.PDF_GRANDE_DEMAIS;
  if (status === 429) return 'Muitas leituras seguidas. Espere um minuto e tente de novo.';
  if (status === 401 || status === 403) return 'Entre na sua conta de novo para ler a receita.';
  return 'Não foi possível ler agora. Confira a internet e tente de novo, ou digite os dados abaixo.';
}
