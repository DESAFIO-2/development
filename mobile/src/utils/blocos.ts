import type { AgentResponse, GuidanceBlockDTO, StockStatusCode } from '@/services/api';

export type PillTone = 'success' | 'warning' | 'danger' | 'neutral' | 'info' | 'primary' | 'gold';

const ROTAS_COBERTURA: Record<string, { label: string; tone: PillTone }> = {
  FARMACIA_POPULAR: { label: 'Farmácia Popular (Gratuito)', tone: 'success' },
  UBS_REME_DF: { label: 'UBS / REME-DF', tone: 'info' },
  FARMACIA_ALTO_CUSTO: { label: 'Alto Custo (CEAF-DF)', tone: 'gold' },
  SISREG_EXAME_CONSULTA: { label: 'SISREG (Consulta / Exame)', tone: 'primary' },
  HOSPITALAR: { label: 'Atendimento Hospitalar', tone: 'warning' },
  NAO_PADRONIZADO: { label: 'Não padronizado no elenco', tone: 'neutral' },
};

export function rotuloRotaCobertura(route?: string | null): { label: string; tone: PillTone } {
  if (!route) return { label: 'A confirmar', tone: 'neutral' };
  return ROTAS_COBERTURA[route] ?? { label: route, tone: 'neutral' };
}

export function rotuloStatusEstoqueOwa(status: StockStatusCode): {
  badge: string;
  tone: PillTone;
  exibirUnidades: boolean;
} {
  switch (status) {
    case 'POSITIVE_SNAPSHOT_FRESH':
      return { badge: 'Registro recente', tone: 'success', exibirUnidades: true };
    case 'POSITIVE_SNAPSHOT_STALE':
      return { badge: 'Defasagem — confirmar', tone: 'warning', exibirUnidades: true };
    case 'EXPLICIT_ZERO_FRESH':
      return { badge: 'Sem saldo recente na fonte', tone: 'danger', exibirUnidades: false };
    case 'NOT_IN_PARTIAL_SNAPSHOT_OWA':
      return { badge: 'Recorte parcial (não confirma falta)', tone: 'info', exibirUnidades: false };
    case 'STOCK_FEED_UNAVAILABLE':
    default:
      return { badge: 'Painel indisponível (>24h)', tone: 'neutral', exibirUnidades: false };
  }
}

export function formatarDataHoraPtBr(iso?: string | null): string | null {
  if (!iso || !iso.trim()) return null;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso.trim();
  const dd = String(d.getDate()).padStart(2, '0');
  const mm = String(d.getMonth() + 1).padStart(2, '0');
  const hh = String(d.getHours()).padStart(2, '0');
  const min = String(d.getMinutes()).padStart(2, '0');
  return `${dd}/${mm} às ${hh}:${min}`;
}

export function limparCitacaoEmRegra(texto: string): string {
  return texto.replace(/\s*\[\s*fonte\s*:[^\]]*\]/gi, '').trim();
}

export function ordenarBlocos(blocos?: GuidanceBlockDTO[] | null): GuidanceBlockDTO[] {
  if (!Array.isArray(blocos) || blocos.length === 0) return [];
  return [...blocos].sort((a, b) => a.block_priority - b.block_priority);
}

export type CanalApoioId = 'SAMU_192' | 'CIATOX_0800' | 'CVV_188' | 'DISQUE_SAUDE_136';

export type TelefoneApoio = {
  id: CanalApoioId;
  numero: string;
  label: string;
  tel: string;
  urgente: boolean;
};

/** Registro único e fechado dos canais oficiais de ligação no chat. */
export const CANAIS_APOIO_OFICIAIS: Record<CanalApoioId, TelefoneApoio> = {
  SAMU_192: {
    id: 'SAMU_192',
    numero: '192',
    label: 'Ligar SAMU 192',
    tel: 'tel:192',
    urgente: true,
  },
  CIATOX_0800: {
    id: 'CIATOX_0800',
    numero: '0800-722-6001',
    label: 'CIATox 0800-722-6001',
    tel: 'tel:08007226001',
    urgente: true,
  },
  CVV_188: {
    id: 'CVV_188',
    numero: '188',
    label: 'Ligar CVV 188 (24h)',
    tel: 'tel:188',
    urgente: true,
  },
  DISQUE_SAUDE_136: {
    id: 'DISQUE_SAUDE_136',
    numero: '136',
    label: 'Disque Saúde 136',
    tel: 'tel:136',
    urgente: false,
  },
};

type RespostaParaCanais = Pick<AgentResponse, 'primary_route' | 'resposta_adicional' | 'card'> & {
  emergency_actions?: CanalApoioId[];
};

const PADROES_CANAIS: readonly { id: CanalApoioId; regex: RegExp }[] = [
  {
    id: 'SAMU_192',
    regex: /\bSAMU\s*\(?\s*192\s*\)?|\bligue\s+(?:imediatamente\s+)?(?:para\s+o\s+)?192\b/i,
  },
  {
    id: 'CIATOX_0800',
    regex: /\b(?:CIATox|Disque-?Intoxica[cç][aã]o)[^.\n]{0,40}0800[-\s]?722[-\s]?6001|\b0800[-\s]?722[-\s]?6001\b/i,
  },
  {
    id: 'CVV_188',
    regex: /\bCVV\b[^.\n]{0,50}\b188\b|\bn[uú]mero\s+188\b/i,
  },
  {
    id: 'DISQUE_SAUDE_136',
    regex: /\bDisque\s+Sa[uú]de\s*\(?\s*136\s*\)?/i,
  },
];

/**
 * Retorna ações de ligação exclusivamente em respostas `BLOQUEADO`,
 * usando ações estruturadas quando presentes ou padrões fechados do serviço
 * sobre a mensagem de triagem (nunca sobre citações ou números incidentais).
 */
export function canaisApoioParaResposta(resposta: RespostaParaCanais | null | undefined): TelefoneApoio[] {
  if (!resposta || resposta.primary_route !== 'BLOQUEADO') return [];

  if (Array.isArray(resposta.emergency_actions) && resposta.emergency_actions.length > 0) {
    const vistos = new Set<CanalApoioId>();
    const acoes: TelefoneApoio[] = [];
    for (const id of resposta.emergency_actions) {
      if (id in CANAIS_APOIO_OFICIAIS && !vistos.has(id)) {
        vistos.add(id);
        acoes.push(CANAIS_APOIO_OFICIAIS[id]);
      }
    }
    return acoes;
  }

  const textoTriagem = (resposta.resposta_adicional ?? '').trim() || (resposta.card?.resumo_acolhedor ?? '').trim();
  if (!textoTriagem) return [];

  return PADROES_CANAIS.filter(({ regex }) => regex.test(textoTriagem)).map(
    ({ id }) => CANAIS_APOIO_OFICIAIS[id],
  );
}
