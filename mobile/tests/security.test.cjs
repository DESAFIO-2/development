const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require('typescript');

// Execute o módulo real com fronteiras nativas simuladas; não é teste de aparelho.
function load(file, mocks) {
  const source = fs.readFileSync(path.join(process.env.REMEDIA_TEST_SOURCE ?? path.join(__dirname, '../src'), file), 'utf8');
  const code = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  const exports = {};
  vm.runInNewContext(code, { exports, require: (id) => {
    if (!(id in mocks)) throw new Error(`Dependência não simulada: ${id}`);
    return mocks[id];
  }, console });
  return exports;
}

function vault(store, beforeWrite = async () => {}) {
  return load('services/sessao.ts', {
    'react-native': { Platform: { OS: 'android' } },
    'expo-secure-store': {
      getItemAsync: async (key) => store.get(key) ?? null,
      setItemAsync: async (key, value) => { await beforeWrite(key, value); store.set(key, value); },
      deleteItemAsync: async (key) => { store.delete(key); },
    },
  }).cofre;
}

test('exclusão remove escrita interrompida inclusive depois de reiniciar', async () => {
  const store = new Map();
  let fail = false;
  const cofre = vault(store, async (key) => {
    if (fail && key.endsWith('.b.1')) throw new Error('falha simulada');
  });
  await cofre.salvar('52998224725', { texto: 'anterior' });
  fail = true;
  await assert.rejects(cofre.salvar('52998224725', { texto: 'SENTINELA'.repeat(300) }));
  assert.equal((await cofre.ler('52998224725')).texto, 'anterior');
  await vault(store).apagar('52998224725');
  assert.equal(store.size, 0);
});

test('leitura espera escrita pendente e isolamento entre CPFs é preservado', async () => {
  const store = new Map();
  let release;
  let entered;
  const gate = new Promise((resolve) => { release = resolve; });
  const started = new Promise((resolve) => { entered = resolve; });
  let pause = false;
  const cofre = vault(store, async (key) => {
    if (pause && key.endsWith('.b.0')) { entered(); await gate; }
  });
  await cofre.salvar('52998224725', { texto: 'antigo' });
  await cofre.salvar('16899535009', { texto: 'outra conta' });
  pause = true;
  const writing = cofre.salvar('52998224725', { texto: 'novo' });
  await started;
  const reading = cofre.ler('52998224725');
  release();
  await writing;
  assert.equal((await reading).texto, 'novo');
  await cofre.apagar('52998224725');
  assert.equal((await cofre.ler('16899535009')).texto, 'outra conta');
});

// Aparelho simulado: notificações agendadas e SecureStore sobrevivem entre "processos".
function aparelhoDeAlarmes({ falharCanal = false } = {}) {
  const scheduled = [];
  const channels = [];
  const deleted = [];
  const store = new Map();
  const notifications = {
    AndroidImportance: { MAX: 5 }, AndroidNotificationVisibility: { PRIVATE: 0, PUBLIC: 1 },
    AndroidNotificationPriority: { MAX: 2 },
    SchedulableTriggerInputTypes: { DAILY: 'daily', TIME_INTERVAL: 'timeInterval' },
    setNotificationHandler() {},
    setNotificationChannelAsync: async (id, config) => {
      if (falharCanal) throw new Error('canal indisponível');
      channels.push({ id, ...config });
    },
    deleteNotificationChannelAsync: async (id) => deleted.push(id),
    setNotificationCategoryAsync: async () => {},
    getPermissionsAsync: async () => ({ granted: true }),
    getAllScheduledNotificationsAsync: async () => scheduled.map((n, i) => ({ identifier: n.identifier ?? `t${i}` })),
    getPresentedNotificationsAsync: async () => [],
    dismissAllNotificationsAsync: async () => {},
    cancelAllScheduledNotificationsAsync: async () => { scheduled.length = 0; },
    cancelScheduledNotificationAsync: async (id) => {
      const i = scheduled.findIndex((n) => n.identifier === id);
      if (i >= 0) scheduled.splice(i, 1);
    },
    scheduleNotificationAsync: async (value) => { scheduled.push(value); return 'test'; },
  };
  const secureStore = {
    getItemAsync: async (key) => store.get(key) ?? null,
    setItemAsync: async (key, value) => { store.set(key, value); },
    deleteItemAsync: async (key) => { store.delete(key); },
  };
  // Cada chamada é um processo novo do app (módulo carregado do zero).
  const abrirApp = () => load('utils/alarms.ts', {
    'react-native': { Platform: { OS: 'android' } },
    'expo-notifications': notifications,
    'expo-secure-store': secureStore,
  });
  return { scheduled, channels, deleted, abrirApp };
}

const REMEDIO = { id: 'id-opaco', nome: 'SENTINELA', dose: '99 mg', horario: '08:00' };

test('notificações não transportam nome ou dose e migram o canal antigo', async () => {
  const { scheduled, channels, deleted, abrirApp } = aparelhoDeAlarmes();
  const alarms = abrirApp();
  assert.equal(await alarms.dispararAlertaDose({ id: 'id-opaco', nome: 'SENTINELA', dose: '99 mg', horario: '12:00' }), true);
  assert.ok(!JSON.stringify(scheduled).includes('SENTINELA'));
  assert.ok(!JSON.stringify(scheduled).includes('99 mg'));
  assert.ok(channels.some((c) => c.id !== 'alarmes-remedios' && c.lockscreenVisibility === 0));
  assert.ok(deleted.includes('alarmes-remedios'));
  await alarms.cancelarAlarmesDiarios();
  assert.equal(scheduled.length, 0);
  assert.equal(alarms.deveCancelarAlarmesQuandoDescarregado(false, false), false);
  assert.equal(alarms.deveCancelarAlarmesQuandoDescarregado(true, true), false);
  assert.equal(alarms.deveCancelarAlarmesQuandoDescarregado(true, false), true);
  const appStateSource = fs.readFileSync(
    path.join(process.env.REMEDIA_TEST_SOURCE ?? path.join(__dirname, '../src'), 'state/app-state.tsx'),
    'utf8',
  );
  assert.ok(appStateSource.includes('deveCancelarAlarmesQuandoDescarregado'));
});

test('reabrir o app sem desbloquear não apaga os alarmes diários', async () => {
  const { scheduled, deleted, abrirApp } = aparelhoDeAlarmes();
  assert.equal(await abrirApp().sincronizarAlarmesDiarios([REMEDIO]), true);
  assert.equal(scheduled.length, 1);
  // Android matou o app; ele volta (tela de bloqueio ou ação "Tomei" da pulseira)
  // e só configura os alarmes, sem ninguém reagendar.
  await abrirApp().configurarAlarmes();
  assert.equal(scheduled.length, 1, 'o alarme diário precisa continuar agendado');
  assert.equal(deleted.filter((id) => id === 'alarmes-remedios').length, 1, 'migração roda uma vez só');
});

test('sem o canal privado os alarmes caem no canal padrão em vez de parar', async () => {
  const { scheduled, abrirApp } = aparelhoDeAlarmes({ falharCanal: true });
  const alarms = abrirApp();
  assert.equal(await alarms.sincronizarAlarmesDiarios([REMEDIO]), true);
  assert.equal(scheduled.length, 1);
  assert.equal(scheduled[0].trigger.channelId, undefined);
  assert.equal(await alarms.dispararAlertaDose(REMEDIO), true);
  assert.equal(scheduled.length, 2, 'repetir a configuração não pode apagar o que já estava agendado');
});
