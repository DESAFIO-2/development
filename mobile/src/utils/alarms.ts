import * as Notifications from 'expo-notifications';
import { AndroidImportance, AndroidNotificationVisibility } from 'expo-notifications';
import * as SecureStore from 'expo-secure-store';
import { Platform } from 'react-native';

/**
 * Alarmes de dose via notificações locais.
 *
 * Pulseiras e relógios pareados (Mi Band, Galaxy Fit/Watch, Amazfit, Apple Watch,
 * Wear OS...) espelham automaticamente as notificações do celular. Por isso o
 * "alerta mini" da pulseira é a própria notificação: título curto, texto curto,
 * vibração forte e dois botões de ação (Tomei / Adiar).
 */

export const CATEGORIA_DOSE = 'dose';
export const ACAO_TOMEI = 'tomei';
export const ACAO_ADIAR = 'adiar';
const CANAL_ANDROID = 'alarmes-remedios-v2';

let configurado = false;
let canalPronto = false;
let configuracao: Promise<void> | null = null;
let fila: Promise<void> = Promise.resolve();

function serializar<T>(tarefa: () => Promise<T>): Promise<T> {
  const proxima = fila.then(tarefa);
  fila = proxima.then(() => undefined, () => undefined);
  return proxima;
}

export async function configurarAlarmes() {
  if (!configuracao) configuracao = configurarAgora().catch((erro) => { configuracao = null; throw erro; });
  await configuracao;
}

/**
 * Migração única do canal público antigo (mostrava o nome do remédio na tela
 * bloqueada) para o canal privado v2. Roda uma vez por aparelho: apagar tudo a
 * cada abertura do app sumiria com os alarmes diários até a pessoa desbloquear.
 */
const CHAVE_MIGRACAO = 'remedia.alarmes.migracao';
const MIGRACAO_ATUAL = 'canal-privado-v2';

async function migrarCanalAntigo() {
  if ((await SecureStore.getItemAsync(CHAVE_MIGRACAO)) === MIGRACAO_ATUAL) return;
  // Os agendados no canal antigo trazem o texto público; saem todos uma única vez
  // e a conta reagenda os diários no canal novo assim que o cofre carregar.
  await Notifications.cancelAllScheduledNotificationsAsync();
  await Notifications.dismissAllNotificationsAsync();
  if (Platform.OS === 'android') {
    await Notifications.deleteNotificationChannelAsync('alarmes-remedios').catch(() => undefined);
  }
  await SecureStore.setItemAsync(CHAVE_MIGRACAO, MIGRACAO_ATUAL);
}

async function configurarAgora() {
  if (configurado || Platform.OS === 'web') return;
  try {
    await migrarCanalAntigo();
  } catch {
    // Sem a marca, tenta de novo na próxima abertura; os alarmes atuais ficam.
    console.warn('[alarmes] migração do canal antigo pendente.');
  }

  Notifications.setNotificationHandler({
    handleNotification: async () => ({
      shouldShowBanner: true,
      shouldShowList: true,
      shouldPlaySound: true,
      shouldSetBadge: false,
    }),
  });

  if (Platform.OS === 'android') {
    try {
      // Sem "sound": no Android ele espera um arquivo de som do app; omitido = som padrão.
      await Notifications.setNotificationChannelAsync(CANAL_ANDROID, {
        name: 'Alarmes de remédios',
        importance: AndroidImportance.MAX,
        vibrationPattern: [0, 600, 250, 600, 250, 600],
        lockscreenVisibility: AndroidNotificationVisibility.PRIVATE,
      });
      canalPronto = true;
    } catch {
      // Sem o canal privado, o Android usa o canal padrão: alarme que toca vale
      // mais que alarme perdido. O conteúdo já é genérico (sem nome do remédio).
      canalPronto = false;
      console.warn('[alarmes] canal privado indisponível; usando o canal padrão.');
    }
  }

  try {
    // Botões que aparecem na notificação — e na tela da pulseira/relógio.
    await Notifications.setNotificationCategoryAsync(CATEGORIA_DOSE, [
      { identifier: ACAO_TOMEI, buttonTitle: '✓ Tomei', options: { opensAppToForeground: false } },
      { identifier: ACAO_ADIAR, buttonTitle: 'Adiar 15 min', options: { opensAppToForeground: false } },
    ]);
  } catch (e) {
    console.warn('[alarmes] não foi possível registrar os botões da notificação.', e);
  }
  configurado = true;
}

async function temPermissao() {
  const atual = await Notifications.getPermissionsAsync();
  if (atual.granted) return true;
  const pedido = await Notifications.requestPermissionsAsync();
  return pedido.granted;
}

export type DoseAlerta = { id?: string; nome: string; dose: string; horario: string };

/** Agenda o alerta de dose para daqui a `segundos` (usado no "Testar alarme"). */
export async function dispararAlertaDose(dose: DoseAlerta, segundos = 5): Promise<boolean> {
  return serializar(() => dispararAgora(dose, segundos));
}

async function dispararAgora(dose: DoseAlerta, segundos: number): Promise<boolean> {
  if (Platform.OS === 'web') return false;
  try {
    await configurarAlarmes();
    if (!(await temPermissao())) return false;
    await agendar(dose, segundos);
    return true;
  } catch (e) {
    console.warn('[alarmes] falha ao agendar o alerta.', e);
    return false;
  }
}

export const PREFIXO_DIARIO = 'remedia-diario-';
export const PREFIXO_ADIAMENTO = 'remedia-adiado-';

export type OpcoesSincronizacaoAlarmes = { ativo?: boolean };

/**
 * Um alarme diário por remédio cadastrado, no horário dele. Refaz tudo a cada
 * mudança na lista ou preferência: cancela os diários anteriores e, quando `ativo`
 * for `false`, cancela também adiamentos pendentes sem pedir permissão.
 */
export async function sincronizarAlarmesDiarios(
  remedios: DoseAlerta[],
  opcoes: OpcoesSincronizacaoAlarmes = {},
): Promise<boolean> {
  return serializar(() => sincronizarAgora(remedios, opcoes));
}

async function sincronizarAgora(
  remedios: DoseAlerta[],
  opcoes: OpcoesSincronizacaoAlarmes = {},
): Promise<boolean> {
  if (Platform.OS === 'web') return false;
  const ativo = opcoes.ativo ?? true;
  try {
    await configurarAlarmes();
    const agendados = await Notifications.getAllScheduledNotificationsAsync();
    const adiamentosPermitidos = new Set(remedios.map((r) => `${PREFIXO_ADIAMENTO}${r.id ?? 'geral'}`));
    await Promise.all(
      agendados
        .filter((n) => {
          if (n.identifier.startsWith(PREFIXO_DIARIO)) return true;
          if (!n.identifier.startsWith(PREFIXO_ADIAMENTO)) return false;
          if (!ativo) return true;
          if (n.identifier === `${PREFIXO_ADIAMENTO}teste` || n.identifier === `${PREFIXO_ADIAMENTO}geral`) {
            return false;
          }
          return !adiamentosPermitidos.has(n.identifier);
        })
        .map((n) => Notifications.cancelScheduledNotificationAsync(n.identifier)),
    );
    if (!ativo || remedios.length === 0) return true;
    if (!(await temPermissao())) return false;
    for (const [indice, r] of remedios.entries()) {
      const [hour, minute] = r.horario.split(':').map(Number);
      await Notifications.scheduleNotificationAsync({
        identifier: `${PREFIXO_DIARIO}${r.id ?? indice}`,
        content: conteudo(r),
        trigger: {
          type: Notifications.SchedulableTriggerInputTypes.DAILY,
          hour,
          minute,
          ...(canalPronto ? { channelId: CANAL_ANDROID } : {}),
        },
      });
    }
    return true;
  } catch (e) {
    console.warn('[alarmes] falha ao agendar os alarmes diários.', e);
    return false;
  }
}

/** Cancela apenas o lembrete adiado de um medicamento específico (ex.: após tomar ou remover). */
export async function cancelarAdiamentoDose(medId: string): Promise<void> {
  await serializar(async () => {
    if (Platform.OS === 'web') return;
    if (configuracao) await configuracao.catch(() => undefined);
    await Notifications.cancelScheduledNotificationAsync(`${PREFIXO_ADIAMENTO}${medId}`).catch(() => undefined);
  });
}

/** Apaga todos os alarmes diários (usado ao apagar os dados do aparelho). */
export async function cancelarAlarmesDiarios(): Promise<void> {
  await serializar(async () => {
    if (Platform.OS === 'web') return;
    if (configuracao) await configuracao.catch(() => undefined);
    await Notifications.cancelAllScheduledNotificationsAsync();
    await Notifications.dismissAllNotificationsAsync();
  });
}

/**
 * Só cancela alarmes quando o estado de sessão já foi conferido e não existe conta salva.
 * No bloqueio por inatividade (5 min em segundo plano), `sessaoSalva` segue `true` e os diários permanecem.
 */
export function deveCancelarAlarmesQuandoDescarregado(
  sessaoVerificada: boolean,
  sessaoSalva: boolean,
): boolean {
  return sessaoVerificada && !sessaoSalva;
}

function conteudo(dose: DoseAlerta): Notifications.NotificationContentInput {
  return {
    // Texto curto de propósito: telas de pulseira mostram ~2 linhas.
    title: 'Lembrete RemedIA',
    body: 'Abra o aplicativo para consultar seu lembrete.',
    categoryIdentifier: CATEGORIA_DOSE,
    sound: 'default',
    priority: Notifications.AndroidNotificationPriority.MAX,
    data: dose.id ? { medId: dose.id } : {},
  };
}

async function agendar(dose: DoseAlerta, segundos: number) {
  await Notifications.scheduleNotificationAsync({
    identifier: `${PREFIXO_ADIAMENTO}${dose.id ?? 'geral'}`,
    content: conteudo(dose),
    trigger: {
      type: Notifications.SchedulableTriggerInputTypes.TIME_INTERVAL,
      seconds: segundos,
      ...(canalPronto ? { channelId: CANAL_ANDROID } : {}),
    },
  });
}
