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

test('F02: preferências normalizam cofre legado, isolam contas e desativam diários e adiamentos', async () => {
  const datas = load('utils/datas.ts', {});
  const dadosMod = load('state/dados.ts', { '@/utils/datas': datas });

  // Compatibilidade com cofre v1 sem campo `preferencias`.
  const legado = dadosMod.normalizarDados({
    versao: 1,
    remedios: [REMEDIO],
    receitas: [],
    consultas: [],
    doses: { dia: datas.chaveDoDia(), registros: {} },
  });
  assert.equal(legado.preferencias.lembretesAtivos, true);

  const mesclado = dadosMod.mesclarPreferenciasCadastro(null, { lembretesAtivos: false });
  assert.equal(mesclado.preferencias.lembretesAtivos, false);

  // Isolamento por CPF no cofre simulado.
  const store = new Map();
  const c = vault(store);
  await c.salvar('52998224725', mesclado);
  await c.salvar('16899535009', dadosMod.dadosVazios());
  const contaA = dadosMod.normalizarDados(await c.ler('52998224725'));
  const contaB = dadosMod.normalizarDados(await c.ler('16899535009'));
  assert.equal(contaA.preferencias.lembretesAtivos, false);
  assert.equal(contaB.preferencias.lembretesAtivos, true);

  // Alarmes: desativar cancela diários e adiamentos sem remover categorias alheias.
  const { scheduled, abrirApp } = aparelhoDeAlarmes();
  const alarms = abrirApp();
  await alarms.configurarAlarmes();
  scheduled.push({ identifier: 'externa-sistema', content: {}, trigger: {} });
  assert.equal(await alarms.sincronizarAlarmesDiarios([REMEDIO], { ativo: true }), true);
  assert.equal(await alarms.dispararAlertaDose(REMEDIO, 900), true);
  assert.equal(scheduled.length, 3);

  await alarms.cancelarAdiamentoDose(REMEDIO.id);
  assert.deepEqual(
    scheduled.map((s) => s.identifier),
    ['externa-sistema', `${alarms.PREFIXO_DIARIO}${REMEDIO.id}`],
  );

  assert.equal(await alarms.dispararAlertaDose(REMEDIO, 900), true);
  assert.equal(scheduled.length, 3);

  // Trocas rápidas em série devem convergir para o último estado (desativado -> 0 alarmes do app).
  await Promise.all([
    alarms.sincronizarAlarmesDiarios([REMEDIO], { ativo: true }),
    alarms.sincronizarAlarmesDiarios([REMEDIO], { ativo: false }),
  ]);
  assert.deepEqual(
    scheduled.map((s) => s.identifier),
    ['externa-sistema'],
  );

  // Reativar agenda exatamente 1 alarme diário por remédio (sem duplicar).
  assert.equal(await alarms.sincronizarAlarmesDiarios([REMEDIO], { ativo: true }), true);
  assert.equal(
    scheduled.filter((s) => s.identifier.startsWith(alarms.PREFIXO_DIARIO)).length,
    1,
  );
});

test('F03: extrairFontes preserva evidências, cai para citações sem fabricar dados e zera em bloqueios', () => {
  const { extrairFontes } = load('utils/fontes.ts', {});

  const comEvidencias = extrairFontes({
    evidencias: [
      {
        chunk_id: 'CHK-1',
        score: 0.9,
        source_id: 'SRC-1',
        document_title: 'Manual REME-DF',
        section: 'Dispensação UBS',
        page_number: 4,
        route_category: 'UBS_REME_DF',
        text: 'Apresentar receita e documento oficial.',
        retriever_name: 'bm25',
      },
      {
        chunk_id: 'CHK-1',
        score: 0.85,
        source_id: 'SRC-1',
        document_title: 'Manual REME-DF',
        section: 'Dispensação UBS',
        page_number: 4,
        route_category: 'UBS_REME_DF',
        text: 'Duplicado.',
        retriever_name: 'bm25',
      },
      {
        chunk_id: 'CHK-2',
        score: 0.7,
        source_id: 'SRC-2',
        document_title: 'Cartilha Farmácia Popular',
        section: '',
        page_number: 0,
        route_category: 'FARMACIA_POPULAR',
        text: 'Trecho válido sem página.',
        retriever_name: 'dense',
      },
    ],
    citacoes: ['[Fonte: CHK-99 | Não usar quando evidencias existem, p. 9]'],
  });
  assert.equal(comEvidencias.length, 2);
  assert.equal(comEvidencias[0].pagina, 4);
  assert.equal(comEvidencias[0].secao, 'Dispensação UBS');
  assert.equal(comEvidencias[1].pagina, undefined);
  assert.equal(comEvidencias[1].secao, undefined);

  const fallbackCitacoes = extrairFontes({
    evidencias: [],
    citacoes: [
      '[Fonte: CHK-10 | Portaria GM/MS nº 1, de 2023, p. 12]',
      '[Fonte: CHK-10 | Portaria GM/MS nº 1, de 2023, p. 12]',
      '[Fonte: CHK-X | FORA_DO_CONTEXTO]',
      'Nota oficial sem página',
    ],
  });
  assert.equal(fallbackCitacoes.length, 2);
  assert.equal(fallbackCitacoes[0].titulo, 'Portaria GM/MS nº 1, de 2023');
  assert.equal(fallbackCitacoes[0].pagina, 12);
  assert.equal(fallbackCitacoes[0].secao, undefined);
  assert.equal(fallbackCitacoes[1].titulo, 'Nota oficial sem página');
  assert.equal(fallbackCitacoes[1].pagina, undefined);

  assert.equal(
    extrairFontes({
      primary_route: 'BLOQUEADO',
      evidencias: [{ chunk_id: 'CHK-1', document_title: 'Algo', page_number: 1, text: 'x' }],
      citacoes: ['[Fonte: CHK-1 | Algo, p. 1]'],
    }).length,
    0,
  );
  assert.equal(
    extrairFontes({
      generation: { status: 'CONTEXTO_REJEITADO' },
      evidencias: [{ chunk_id: 'CHK-1', document_title: 'Algo', page_number: 1, text: 'x' }],
      citacoes: [],
    }).length,
    0,
  );
});

test('F05: termo LGPD versionado, acessível fora dos guards e sem promessas enganosas', () => {
  const srcRoot = process.env.REMEDIA_TEST_SOURCE ?? path.join(__dirname, '../src');
  const apiSource = fs.readFileSync(path.join(srcRoot, 'services/api.ts'), 'utf8');
  const apiVersao = /export const VERSAO_TERMO_LGPD = ['"]([^'"]+)['"]/.exec(apiSource)?.[1];
  assert.ok(apiVersao, 'VERSAO_TERMO_LGPD precisa estar definida em services/api.ts');

  const termoMod = load('legal/termoLgpd.ts', { '@/services/api': { VERSAO_TERMO_LGPD: apiVersao } });
  assert.equal(termoMod.VERSAO_TERMO_LGPD, apiVersao);
  assert.ok(Array.isArray(termoMod.SECOES_TERMO_LGPD) && termoMod.SECOES_TERMO_LGPD.length >= 4);

  const backendUsuarioPath = path.join(__dirname, '../../backend/app/domain/usuario.py');
  if (fs.existsSync(backendUsuarioPath)) {
    const backendSource = fs.readFileSync(backendUsuarioPath, 'utf8');
    const backendVersao = /VERSAO_TERMO_LGPD\s*=\s*["']([^"']+)["']/.exec(backendSource)?.[1];
    assert.equal(termoMod.VERSAO_TERMO_LGPD, backendVersao);
  }

  const layoutSource = fs.readFileSync(path.join(srcRoot, 'app/_layout.tsx'), 'utf8');
  const ultimoProtected = layoutSource.lastIndexOf('</Stack.Protected>');
  const rotaTermos = layoutSource.indexOf('name="termos-lgpd"');
  assert.ok(ultimoProtected > 0 && rotaTermos > ultimoProtected, 'termos-lgpd deve ficar fora dos Stack.Protected');

  const cadastroSource = fs.readFileSync(path.join(srcRoot, 'app/(auth)/cadastro.tsx'), 'utf8');
  const perfilSource = fs.readFileSync(path.join(srcRoot, 'app/perfil.tsx'), 'utf8');
  assert.ok(cadastroSource.includes("router.push('/termos-lgpd')"));
  assert.ok(perfilSource.includes("router.push('/termos-lgpd')"));
  assert.ok(!/só neste celular|só no aparelho/i.test(cadastroSource + perfilSource));
  assert.ok(!/Alarme sonoro dos remédios|RemedIA responde por voz|Letras maiores/.test(cadastroSource + perfilSource));
});

// Leitura de receita em PDF: só sugere remédios; nunca esconde orientação de bloqueio.
function leituraReceita() {
  return load('utils/leitura-receita.ts', {});
}

function respostaLeitura(extra) {
  return {
    sucesso: true,
    modalidades_recebidas: ['pdf'],
    requer_confirmacao_usuario: false,
    candidatos_extraidos: [],
    relatorios_entrada: [],
    resultado_agentes: null,
    motivo_falha_ou_bloqueio: null,
    mensagem_orientacao: null,
    ...extra,
  };
}

function candidato(extra) {
  return {
    texto_origem: 'Losartana Potássica 50 mg - Comprimido',
    dcb_sugerido: 'LOSARTANA POTÁSSICA',
    concentracao_sugerida: '50 mg',
    forma_sugerida: 'comprimido',
    origem_canal: 'pdf',
    status_resolucao: 'EXATO_CATALOGO',
    opcoes_autocomplete: [],
    ...extra,
  };
}

test('leitura de PDF marca só o que o catálogo reconheceu exatamente', () => {
  const { interpretarLeitura } = leituraReceita();
  const { aviso, opcoes } = interpretarLeitura(
    respostaLeitura({
      candidatos_extraidos: [
        candidato({}),
        candidato({}),
        candidato({ dcb_sugerido: 'OMEPRAZOL', concentracao_sugerida: '20 mg', status_resolucao: 'SUGESTAO_ORTOGRAFICA', texto_origem: 'Omeprazou 20 mg' }),
        candidato({ status_resolucao: 'AMBIGUO_REQUER_CONFIRMACAO', dcb_sugerido: 'FLUOXETINA', opcoes_autocomplete: ['Fluoxetina 20 mg cápsula', 'Fluoxetina 20 mg comprimido'] }),
        candidato({ status_resolucao: 'NAO_IDENTIFICADO', dcb_sugerido: null, texto_origem: 'Remédio X 10 mg' }),
        candidato({ origem_canal: 'voz', dcb_sugerido: 'DIPIRONA' }),
      ],
    })
  );
  assert.equal(aviso, null);
  // JSON: o módulo roda em outro contexto `vm`, com outro protótipo de Array.
  assert.deepEqual(
    JSON.parse(JSON.stringify(opcoes.map((o) => [o.rotulo, o.sugerida]))),
    [
      ['Losartana Potássica 50 mg', true],
      ['Omeprazol 20 mg', false],
      ['Fluoxetina 20 mg cápsula', false],
      ['Fluoxetina 20 mg comprimido', false],
      ['Remédio X 10 mg', false],
    ]
  );
  assert.ok(opcoes.slice(1).every((o) => o.aviso));
});

test('orientação de bloqueio (SAMU 192) aparece mesmo com remédios na lista', () => {
  const { interpretarLeitura } = leituraReceita();
  const orientacao = 'Em caso de emergência, ligue agora para o SAMU 192.';
  const { aviso, opcoes } = interpretarLeitura(
    respostaLeitura({
      candidatos_extraidos: [candidato({})],
      motivo_falha_ou_bloqueio: 'BLOQUEADO',
      resultado_agentes: { card: { resumo_acolhedor: orientacao } },
    })
  );
  assert.equal(aviso, orientacao);
  assert.equal(opcoes.length, 1);
});

test('PDF escaneado e erros de envio explicam o que fazer sem ecoar o arquivo', () => {
  const { interpretarLeitura, mensagemErroEnvio } = leituraReceita();
  const escaneado = interpretarLeitura(
    respostaLeitura({ sucesso: false, motivo_falha_ou_bloqueio: 'PDF_SEM_TEXTO_DIGITAL', mensagem_orientacao: 'texto do servidor' })
  );
  assert.match(escaneado.aviso, /foto ou digitalização/);
  assert.equal(escaneado.opcoes.length, 0);
  assert.match(interpretarLeitura(respostaLeitura({ sucesso: false, motivo_falha_ou_bloqueio: 'PDF_OPENACTION_ACAO' })).aviso, /com segurança/);
  assert.match(interpretarLeitura(respostaLeitura({})).aviso, /Não achamos nomes de remédio/);
  assert.match(mensagemErroEnvio(413), /5 MB/);
  assert.match(mensagemErroEnvio(429), /um minuto/);
  assert.match(mensagemErroEnvio(null), /internet/);
});

test('pasta de fotos de receita não expõe o CPF e separa um CPF do outro', () => {
  const { pastaFotosDoCpf } = load('services/sessao.ts', {
    'react-native': { Platform: { OS: 'android' } },
    'expo-secure-store': {},
  });
  const a = pastaFotosDoCpf('529.982.247-25');
  assert.match(a, /^fotos-[0-9a-f]{16}$/);
  assert.ok(!a.includes('52998224725') && !a.includes('529982'));
  assert.equal(a, pastaFotosDoCpf('52998224725'));
  assert.notEqual(a, pastaFotosDoCpf('11144477735'));
});
