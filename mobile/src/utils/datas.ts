/** Datas no formato brasileiro (DD/MM/AAAA) e horários (HH:MM), sem biblioteca extra. */

const DIA_MS = 24 * 60 * 60 * 1000;
const SEMANA = ['DOM', 'SEG', 'TER', 'QUA', 'QUI', 'SEX', 'SÁB'];
const MESES = ['JAN', 'FEV', 'MAR', 'ABR', 'MAI', 'JUN', 'JUL', 'AGO', 'SET', 'OUT', 'NOV', 'DEZ'];

const pad = (n: number) => String(n).padStart(2, '0');

/** "DD/MM/AAAA" -> Date à meia-noite local, ou null se a data não existe (ex.: 31/02). */
export function lerDataBR(texto: string): Date | null {
  const m = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(texto.trim());
  if (!m) return null;
  const [dia, mes, ano] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const d = new Date(ano, mes - 1, dia);
  if (d.getFullYear() !== ano || d.getMonth() !== mes - 1 || d.getDate() !== dia) return null;
  return d;
}

/** "HH:MM" válido (00:00 a 23:59)? */
export function horarioValido(texto: string): boolean {
  const m = /^(\d{2}):(\d{2})$/.exec(texto.trim());
  return !!m && Number(m[1]) < 24 && Number(m[2]) < 60;
}

export function maskHora(v: string) {
  return v
    .replace(/\D/g, '')
    .slice(0, 4)
    .replace(/(\d{2})(\d)/, '$1:$2');
}

export function hojeMeiaNoite(agora = new Date()): Date {
  return new Date(agora.getFullYear(), agora.getMonth(), agora.getDate());
}

/** Chave do dia local ("AAAA-MM-DD"), para zerar as doses na virada do dia. */
export function chaveDoDia(agora = new Date()): string {
  return `${agora.getFullYear()}-${pad(agora.getMonth() + 1)}-${pad(agora.getDate())}`;
}

/** Dias inteiros de hoje até a data (negativo = já passou). */
export function diasAte(data: Date, agora = new Date()): number {
  return Math.round((data.getTime() - hojeMeiaNoite(agora).getTime()) / DIA_MS);
}

export function horaAgora(agora = new Date()): string {
  return `${pad(agora.getHours())}:${pad(agora.getMinutes())}`;
}

/** Minutos desde a meia-noite de "HH:MM". */
export function minutosDoDia(horario: string): number {
  const [h, m] = horario.split(':').map(Number);
  return h * 60 + m;
}

export function partesDaData(data: Date) {
  return { diaSemana: SEMANA[data.getDay()], dia: pad(data.getDate()), mes: MESES[data.getMonth()] };
}
