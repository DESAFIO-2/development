import type { AgentResponse, RetrievalHitDTO } from '@/services/api';

export type FonteNormalizada = {
  id: string;
  titulo: string;
  secao?: string;
  pagina?: number;
  rota?: string;
  trecho?: string;
};

type RespostaFontes = Pick<AgentResponse, 'evidencias' | 'citacoes'> & {
  primary_route?: string;
  generation?: { status?: string } | null;
};

const STATUS_BLOQUEADOS = new Set(['BLOQUEADO', 'CONTEXTO_REJEITADO', 'SAIDA_REJEITADA']);

function textoLimpo(v: unknown): string | undefined {
  if (typeof v !== 'string') return undefined;
  const s = v.trim();
  return s.length > 0 ? s : undefined;
}

function normalizarPagina(v: unknown): number | undefined {
  return typeof v === 'number' && Number.isInteger(v) && v > 0 ? v : undefined;
}

function extrairDeHit(hit: Partial<RetrievalHitDTO>, index: number): { fonte: FonteNormalizada; chave: string } | null {
  const chunkId = textoLimpo(hit?.chunk_id);
  const titulo = textoLimpo(hit?.document_title) ?? textoLimpo(hit?.source_id);
  if (!titulo) return null;

  const secao = textoLimpo(hit?.section);
  const pagina = normalizarPagina(hit?.page_number);
  const rota = textoLimpo(hit?.route_category);
  const trecho = textoLimpo(hit?.text);
  const id = chunkId ?? `ev-${index}`;
  const chave = chunkId ? `id:${chunkId}` : `doc:${titulo}|${secao ?? ''}|${pagina ?? ''}`;

  return {
    chave,
    fonte: {
      id,
      titulo,
      ...(secao ? { secao } : {}),
      ...(pagina !== undefined ? { pagina } : {}),
      ...(rota ? { rota } : {}),
      ...(trecho ? { trecho } : {}),
    },
  };
}

function extrairDeCitacao(citacao: unknown, index: number): { fonte: FonteNormalizada; chave: string } | null {
  const limpa = textoLimpo(citacao);
  if (!limpa || /FORA_DO_CONTEXTO/i.test(limpa)) return null;

  const semColchetes = limpa.replace(/^\[/, '').replace(/\]$/, '').trim();
  const comPrefixo = /^Fonte:\s*([^|]+?)\s*\|\s*(.+)$/i.exec(semColchetes);
  if (comPrefixo) {
    const chunkId = textoLimpo(comPrefixo[1]);
    const resto = comPrefixo[2].trim();
    const comPagina = /^(.*),\s*p\.\s*(\d+)$/i.exec(resto);
    const titulo = textoLimpo(comPagina ? comPagina[1] : resto);
    if (!titulo || /FORA_DO_CONTEXTO/i.test(titulo)) return null;
    const pagNum = comPagina ? normalizarPagina(Number(comPagina[2])) : undefined;
    const id = chunkId ?? `cit-${index}`;
    const chave = chunkId ? `id:${chunkId}` : `cit:${titulo}|${pagNum ?? ''}`;
    return {
      chave,
      fonte: {
        id,
        titulo,
        ...(pagNum !== undefined ? { pagina: pagNum } : {}),
      },
    };
  }

  return {
    chave: `cit:${limpa}`,
    fonte: { id: `cit-${index}`, titulo: limpa },
  };
}

/**
 * Extrai e deduplica fontes reais de `AgentResponse` sem inventar título, página
 * ou seção ausente. Recorre a `citacoes` apenas quando `evidencias` vier vazia.
 */
export function extrairFontes(resposta: RespostaFontes | null | undefined): FonteNormalizada[] {
  if (!resposta) return [];
  if (resposta.primary_route === 'BLOQUEADO') return [];
  if (resposta.generation?.status && STATUS_BLOQUEADOS.has(resposta.generation.status)) return [];

  const vistas = new Set<string>();
  const saida: FonteNormalizada[] = [];

  if (Array.isArray(resposta.evidencias)) {
    resposta.evidencias.forEach((hit, index) => {
      const item = extrairDeHit(hit, index);
      if (!item || vistas.has(item.chave)) return;
      vistas.add(item.chave);
      saida.push(item.fonte);
    });
  }

  if (saida.length === 0 && Array.isArray(resposta.citacoes)) {
    resposta.citacoes.forEach((cit, index) => {
      const item = extrairDeCitacao(cit, index);
      if (!item || vistas.has(item.chave)) return;
      vistas.add(item.chave);
      saida.push(item.fonte);
    });
  }

  return saida;
}
