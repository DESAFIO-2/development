/**
 * Dados que o próprio usuário cadastra no app. Tudo começa vazio: nada aqui é
 * exemplo. Status, contagens e avisos são calculados a partir do que foi cadastrado.
 */

import { chaveDoDia, diasAte, lerDataBR, minutosDoDia } from '@/utils/datas';

export type Remedio = {
  id: string;
  nome: string;
  /** Ex.: "50 mg", "18 UI". */
  dose: string;
  /** "HH:MM", todo dia. */
  horario: string;
  instrucao: string;
  /** Alta prioridade: destaque e alarme insistente. */
  prioridade: boolean;
  /** Quantas unidades ainda há em casa (opcional). */
  estoque?: number;
};

export type TipoReceita = 'Uso Contínuo' | 'Controle Especial' | 'Simples';

export type Receita = {
  id: string;
  medicamento: string;
  posologia: string;
  medico: string;
  crm: string;
  /** "DD/MM/AAAA". */
  emitida: string;
  /** "DD/MM/AAAA". */
  validade: string;
  tipo: TipoReceita;
  /** Nome do arquivo da foto na pasta privada do app (só neste aparelho; nunca é lida nem enviada). */
  foto?: string;
};

export type Consulta = {
  id: string;
  tipo: 'consulta' | 'exame';
  /** Profissional (consulta) ou nome do exame. */
  titulo: string;
  especialidade: string;
  /** "DD/MM/AAAA". */
  data: string;
  /** "HH:MM". */
  hora: string;
  local: string;
  observacao: string;
};

export type EstadoDose = 'tomada' | 'adiada';
export type RegistroDose = { estado: EstadoDose; hora: string };

export type PreferenciasUsuario = {
  lembretesAtivos: boolean;
};

export type DadosUsuario = {
  versao: 1;
  remedios: Remedio[];
  receitas: Receita[];
  consultas: Consulta[];
  /** Doses de um dia só: na virada do dia, recomeça. */
  doses: { dia: string; registros: Record<string, RegistroDose> };
  preferencias: PreferenciasUsuario;
};

export function dadosVazios(): DadosUsuario {
  return {
    versao: 1,
    remedios: [],
    receitas: [],
    consultas: [],
    doses: { dia: chaveDoDia(), registros: {} },
    preferencias: { lembretesAtivos: true },
  };
}

/** Aceita o que veio do cofre só se tiver o formato esperado; senão, começa vazio. */
export function normalizarDados(bruto: unknown): DadosUsuario {
  const vazio = dadosVazios();
  if (!bruto || typeof bruto !== 'object' || (bruto as DadosUsuario).versao !== 1) return vazio;
  const d = bruto as Partial<DadosUsuario>;
  const lista = <T,>(v: T[] | undefined) => (Array.isArray(v) ? v : []);
  const doses = d.doses && d.doses.dia === chaveDoDia() ? d.doses : vazio.doses;
  const brutoPrefs = d.preferencias;
  const lembretesAtivos =
    brutoPrefs && typeof brutoPrefs === 'object' && typeof brutoPrefs.lembretesAtivos === 'boolean'
      ? brutoPrefs.lembretesAtivos
      : true;
  return {
    versao: 1,
    remedios: lista(d.remedios),
    receitas: lista(d.receitas),
    consultas: lista(d.consultas),
    doses: { dia: doses.dia, registros: doses.registros ?? {} },
    preferencias: { lembretesAtivos },
  };
}

/** Grava preferências iniciais escolhidas no cadastro sem descartar dados já existentes no cofre. */
export function mesclarPreferenciasCadastro(bruto: unknown, iniciais?: PreferenciasUsuario): DadosUsuario {
  const base = normalizarDados(bruto);
  if (!iniciais) return base;
  return {
    ...base,
    preferencias: { lembretesAtivos: Boolean(iniciais.lembretesAtivos) },
  };
}

export function novoId(prefixo: string): string {
  return `${prefixo}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

/* ---------------------------------- Receitas --------------------------------- */

export type StatusReceita = 'ativa' | 'vencendo' | 'vencida';
/** Receita "vencendo" quando faltam até 7 dias. */
export const DIAS_AVISO_RECEITA = 7;

export function situacaoReceita(r: Receita, agora = new Date()) {
  const validade = lerDataBR(r.validade);
  const emitida = lerDataBR(r.emitida);
  const diasRestantes = validade ? diasAte(validade, agora) : 0;
  const diasTotais = validade && emitida ? Math.max(1, Math.round((validade.getTime() - emitida.getTime()) / 86_400_000)) : 1;
  const status: StatusReceita = diasRestantes < 0 ? 'vencida' : diasRestantes <= DIAS_AVISO_RECEITA ? 'vencendo' : 'ativa';
  return { status, diasRestantes: Math.max(0, diasRestantes), diasTotais };
}

/* ----------------------------------- Doses ----------------------------------- */

export type SituacaoDose = 'tomada' | 'adiada' | 'atrasada' | 'aguardando';

export function situacaoDose(r: Remedio, registro: RegistroDose | undefined, agora = new Date()) {
  const atual = agora.getHours() * 60 + agora.getMinutes();
  const minutos = atual - minutosDoDia(r.horario);
  if (registro?.estado === 'tomada') return { situacao: 'tomada' as const, minutos };
  if (registro?.estado === 'adiada') return { situacao: 'adiada' as const, minutos };
  return { situacao: (minutos > 0 ? 'atrasada' : 'aguardando') as SituacaoDose, minutos };
}

export function porHorario<T extends { horario: string }>(lista: T[]): T[] {
  return [...lista].sort((a, b) => minutosDoDia(a.horario) - minutosDoDia(b.horario));
}

/** "em 38 min", "há 1 h 5 min". */
export function textoMinutos(minutos: number): string {
  const abs = Math.abs(minutos);
  const h = Math.floor(abs / 60);
  const m = abs % 60;
  const t = h > 0 ? `${h} h${m ? ` ${m} min` : ''}` : `${m} min`;
  return minutos > 0 ? `há ${t}` : `em ${t}`;
}

/* -------------------------------- Consultas ---------------------------------- */

export function proximasConsultas(consultas: Consulta[], agora = new Date()) {
  return consultas
    .map((c) => ({ c, data: lerDataBR(c.data) }))
    .filter((x): x is { c: Consulta; data: Date } => !!x.data && diasAte(x.data, agora) >= 0)
    .sort((a, b) => a.data.getTime() - b.data.getTime() || minutosDoDia(a.c.hora) - minutosDoDia(b.c.hora));
}

/* ------------------------------ Avisos do app -------------------------------- */

export type Aviso = {
  id: string;
  icone: string;
  tone: 'danger' | 'warning' | 'success' | 'info';
  titulo: string;
  texto: string;
};

/** Avisos calculados na hora a partir dos dados do usuário (nada fica guardado). */
export function avisosDoUsuario(d: DadosUsuario, ubs: string, agora = new Date()): Aviso[] {
  const avisos: Aviso[] = [];
  for (const r of porHorario(d.remedios)) {
    const s = situacaoDose(r, d.doses.registros[r.id], agora);
    if (s.situacao === 'atrasada') {
      avisos.push({
        id: `dose-${r.id}`,
        icone: 'alarm',
        tone: 'danger',
        titulo: `Dose atrasada: ${r.nome} ${r.dose}`.trim(),
        texto: `O horário das ${r.horario} passou. Confirme se já tomou.`,
      });
    }
    if (r.estoque !== undefined && r.estoque <= 5) {
      avisos.push({
        id: `estoque-${r.id}`,
        icone: 'inventory_2',
        tone: 'warning',
        titulo: `Estoque baixo: ${r.nome}`,
        texto: r.estoque === 0 ? 'Acabou o remédio em casa.' : `Restam ${r.estoque} em casa. Veja onde retirar.`,
      });
    }
  }
  for (const rec of d.receitas) {
    const s = situacaoReceita(rec, agora);
    if (s.status === 'vencendo') {
      avisos.push({
        id: `receita-${rec.id}`,
        icone: 'prescriptions',
        tone: 'warning',
        titulo: `Receita de ${rec.medicamento} vence em ${s.diasRestantes} ${s.diasRestantes === 1 ? 'dia' : 'dias'}`,
        texto: ubs ? `Peça a renovação na ${ubs} para não ficar sem o remédio.` : 'Peça a renovação na sua UBS.',
      });
    }
  }
  for (const { c, data } of proximasConsultas(d.consultas, agora)) {
    const dias = diasAte(data, agora);
    if (dias <= 1) {
      avisos.push({
        id: `consulta-${c.id}`,
        icone: 'event',
        tone: 'info',
        titulo: `${c.tipo === 'exame' ? 'Exame' : 'Consulta'} ${dias === 0 ? 'hoje' : 'amanhã'} às ${c.hora}`,
        texto: [c.especialidade, c.titulo, c.local].filter(Boolean).join(' • '),
      });
    }
  }
  return avisos;
}
