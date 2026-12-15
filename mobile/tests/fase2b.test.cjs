/* global __dirname */
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require('typescript');

function load(file, mocks = {}, extraGlobals = {}) {
  const source = fs.readFileSync(
    path.join(process.env.REMEDIA_TEST_SOURCE ?? path.join(__dirname, '../src'), file),
    'utf8',
  );
  const code = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const exports = {};
  vm.runInNewContext(code, {
    exports,
    require: (id) => {
      if (!(id in mocks)) throw new Error(`Dependência não simulada: ${id}`);
      return mocks[id];
    },
    console,
    URLSearchParams,
    Headers,
    AbortController,
    setTimeout,
    clearTimeout,
    __DEV__: true,
    ...extraGlobals,
  });
  return exports;
}

test('Onda 1 territorio: CEP DF, critérios territoriais distintos, CNES para Sua UBS e contexto legado', () => {
  const t = load('utils/territorio.ts');

  assert.equal(t.limparCep('72225-000abc'), '72225000');
  assert.equal(t.formatarCep('72225000'), '72225-000');
  assert.equal(t.cepValido('72225-000'), true);
  assert.equal(t.cepValido('00000-000'), false);
  assert.equal(t.cepPertenceAoDf('72225-000'), true);
  assert.equal(t.cepPertenceAoDf('70040-010'), true);
  assert.equal(t.cepPertenceAoDf('73699-999'), true);
  assert.equal(t.cepPertenceAoDf('01001-000'), false);
  assert.equal(t.cepPertenceAoDf('74000-000'), false);

  // Distinção obrigatória entre referencia_territorial e cep_unidade.
  const ref = t.descreverCriterioTerritorial('referencia_territorial', 'ses_df');
  const unidade = t.descreverCriterioTerritorial('cep_unidade', 'cep_unidade');
  const sugestao = t.descreverCriterioTerritorial('sugestao_territorial', 'viacep');
  const manual = t.descreverCriterioTerritorial('manual');
  assert.ok(/confirmada pela SES-DF/i.test(ref.titulo));
  assert.ok(/coincide com o da UBS/i.test(unidade.titulo));
  assert.ok(!/confirmada/i.test(unidade.titulo));
  assert.ok(/Sugestão territorial/i.test(sugestao.titulo));
  assert.ok(/manualmente/i.test(manual.titulo));

  const ctx = t.extrairContextoTerritorial({
    cep: '72225000',
    regiaoAdministrativa: 'Ceilândia',
    ubsReferencia: 'UBS 2 de Ceilândia',
    ubsCnes: '0010500',
    criterioTerritorial: 'referencia_territorial',
  });
  assert.deepStrictEqual(JSON.parse(JSON.stringify(ctx)), {
    cep: '72225-000',
    regiao_administrativa: 'Ceilândia',
    ubs_referencia: 'UBS 2 de Ceilândia',
    ubs_cnes: '0010500',
    criterio_territorial: 'referencia_territorial',
  });

  // Prioridade por CNES evita falso positivo de nome e aceita nome quando CNES não está preenchido.
  assert.equal(t.ehUbsDoUsuario({ cnes: '0010500', name: 'Outro Nome' }, ctx), true);
  assert.equal(t.ehUbsDoUsuario({ cnes: '9999999', name: 'UBS 2 de Ceilândia' }, ctx), false);
  assert.equal(
    t.ehUbsDoUsuario(
      { cnes: '9999999', name: 'UBS 1 - Asa Sul' },
      { ubs_cnes: '', ubs_referencia: 'UBS 1 - Asa Sul' },
    ),
    true,
  );

  // Retrocompatibilidade com perfis legados sem `regiaoAdministrativa`.
  assert.deepStrictEqual(
    JSON.parse(
      JSON.stringify(
        t.extrairContextoTerritorial({
          ubs: 'UBS 1 - Asa Sul',
        }),
      ),
    ),
    {
      cep: '',
      regiao_administrativa: 'Asa Sul',
      ubs_referencia: 'UBS 1 - Asa Sul',
      ubs_cnes: '',
      criterio_territorial: '',
    },
  );

  assert.equal(t.coordenadaVerificada({ coord_verified: true }), true);
  assert.equal(t.coordenadaVerificada({ coord_verified: false, coordinates_verified: false }), false);
  assert.equal(t.temEstoqueTempoReal({ stock_realtime: false }), false);
  assert.equal(t.temEstoqueTempoReal({ stock_realtime: null }), false);
  assert.equal(t.temEstoqueTempoReal({ stock_realtime: true }), true);
});

test('Onda 1 blocos: ordenação, OWA sem ruptura falsa e contrato fechado para botões de ligação', () => {
  const b = load('utils/blocos.ts');

  const ordenados = b.ordenarBlocos([
    { block_id: 'B5', block_priority: 5, block_type: 'UNIDADES_TERRITORIAIS' },
    { block_id: 'B1', block_priority: 1, block_type: 'COBERTURA_NORMATIVA' },
    { block_id: 'B3', block_priority: 3, block_type: 'ESTOQUE_TEMPORAL' },
  ]);
  assert.deepStrictEqual(
    Array.from(ordenados.map((x) => x.block_id)),
    ['B1', 'B3', 'B5'],
  );

  const owaParcial = b.rotuloStatusEstoqueOwa('NOT_IN_PARTIAL_SNAPSHOT_OWA');
  assert.equal(owaParcial.exibirUnidades, false);
  assert.ok(/não confirma falta/i.test(owaParcial.badge));

  const owaIndisponivel = b.rotuloStatusEstoqueOwa('STOCK_FEED_UNAVAILABLE');
  assert.equal(owaIndisponivel.exibirUnidades, false);

  assert.equal(
    b.limparCitacaoEmRegra('Receita vale 180 dias. [Fonte: CHK-1 | Portaria 1, p. 3]'),
    'Receita vale 180 dias.',
  );

  // Positivos: somente em primary_route === 'BLOQUEADO' com menção explícita de serviço.
  const samuCiatox = b.canaisApoioParaResposta({
    primary_route: 'BLOQUEADO',
    resposta_adicional:
      'ALERTA DE EMERGÊNCIA: ligue imediatamente para o SAMU (192) ou para o Disque-Intoxicação / CIATox (0800-722-6001).',
    card: { resumo_acolhedor: '' },
  });
  assert.deepStrictEqual(
    Array.from(samuCiatox.map((x) => x.numero)),
    ['192', '0800-722-6001'],
  );

  const cvv = b.canaisApoioParaResposta({
    primary_route: 'BLOQUEADO',
    resposta_adicional: 'Ligue gratuitamente para o CVV (Centro de Valorização da Vida) no número 188, ou acione o SAMU (192).',
    card: { resumo_acolhedor: '' },
  });
  assert.deepStrictEqual(
    Array.from(cvv.map((x) => x.numero)),
    ['192', '188'],
  );

  // Ações estruturadas têm precedência e incluem 136 quando especificado.
  const estruturado = b.canaisApoioParaResposta({
    primary_route: 'BLOQUEADO',
    resposta_adicional: 'Texto qualquer.',
    card: { resumo_acolhedor: '' },
    emergency_actions: ['SAMU_192', 'DISQUE_SAUDE_136', 'SAMU_192'],
  });
  assert.deepStrictEqual(
    Array.from(estruturado.map((x) => x.numero)),
    ['192', '136'],
  );

  // Negativos: números em citações, páginas ou rotas não bloqueadas NÃO podem virar botão de ligação.
  assert.equal(
    b.canaisApoioParaResposta({
      primary_route: 'FARMACIA_POPULAR',
      resposta_adicional: 'SAMU (192), CVV 188, Disque Saúde 136 e CIATox 0800-722-6001.',
      card: { resumo_acolhedor: '' },
    }).length,
    0,
  );
  assert.equal(
    b.canaisApoioParaResposta({
      primary_route: 'BLOQUEADO',
      resposta_adicional:
        'Aviso Importante (Lei nº 12.842/2013): conforme Portaria nº 188, p. 192, e Resolução 136, procure sua UBS.',
      card: { resumo_acolhedor: '' },
    }).length,
    0,
  );
});

test('Onda 1 api: serialização de cep, raio_km, rede, offset, AbortSignal e validação de lookupCep', async () => {
  const calls = [];
  const api = load(
    'services/api.ts',
    { 'react-native': { Platform: { OS: 'android' } } },
    {
      fetch: async (url, init) => {
        calls.push({ url, init });
        return {
          ok: true,
          status: 200,
          json: async () => ({
            ra: 'Ceilândia',
            total: 1,
            update_schedule: null,
            escopo_aplicado: 'perimetro',
            raio_km_aplicado: 5,
            items: [],
          }),
        };
      },
    },
  );

  const ac = new AbortController();
  const resp = await api.fetchNearbyPharmacies(
    {
      cep: '72210-120',
      raio_km: 5,
      rede: 'todas',
      offset: 8,
      limite: 8,
    },
    'https://api.exemplo.org',
    ac.signal,
  );
  assert.equal(resp.escopo_aplicado, 'perimetro');
  assert.equal(calls.length, 1);
  assert.ok(calls[0].url.includes('cep=72210-120'));
  assert.ok(calls[0].url.includes('raio_km=5'));
  assert.ok(calls[0].url.includes('rede=todas'));
  assert.ok(calls[0].url.includes('offset=8'));
  assert.ok(calls[0].url.includes('limite=8'));

  // Aborta requisição em voo via AbortSignal externo.
  const acAbort = new AbortController();
  const apiAbort = load(
    'services/api.ts',
    { 'react-native': { Platform: { OS: 'android' } } },
    {
      fetch: (_url, init) =>
        new Promise((_resolve, reject) => {
          init.signal.addEventListener('abort', () => {
            const err = new Error('Aborted');
            err.name = 'AbortError';
            reject(err);
          });
        }),
    },
  );
  const p = apiAbort.fetchNearbyPharmacies({ cep: '72210-120', raio_km: 5 }, 'https://api.exemplo.org', acAbort.signal);
  acAbort.abort();
  await assert.rejects(p, (e) => e.name === 'AbortError');

  // Simula expo/fetch no SDK 58 lançando FetchError com name === 'Error' ao cancelar.
  const acExpo = new AbortController();
  const apiExpoAbort = load(
    'services/api.ts',
    { 'react-native': { Platform: { OS: 'android' } } },
    {
      fetch: (_url, init) =>
        new Promise((_resolve, reject) => {
          init.signal.addEventListener('abort', () => {
            reject(new Error('fetch failed: Fetch request has been canceled'));
          });
        }),
    },
  );
  const pExpo = apiExpoAbort.lookupCep('72225-000', 'https://api.exemplo.org', acExpo.signal);
  acExpo.abort();
  await assert.rejects(pExpo, (e) => e.name === 'AbortError');

  await assert.rejects(api.lookupCep('123', 'https://api.exemplo.org'), (e) => e.status === 422);
});

test('Onda 2 auth: atualizarTerritorio persiste no cofre e sobrevive a sair() -> entrar()', async () => {
  const territorio = load('utils/territorio.ts');

  const states = [];
  const refs = [];
  let hookIdx = 0;
  let hookRefIdx = 0;
  let hookCallbacks = new Map();

  const ReactMock = {
    useState(init) {
      const i = hookIdx++;
      if (!(i in states)) states[i] = typeof init === 'function' ? init() : init;
      return [
        states[i],
        (val) => {
          states[i] = typeof val === 'function' ? val(states[i]) : val;
        },
      ];
    },
    useRef(init) {
      const i = hookRefIdx++;
      if (!(i in refs)) refs[i] = { current: init };
      return refs[i];
    },
    useCallback(fn, deps) {
      const key = `${fn.toString().slice(0, 60)}:${JSON.stringify(deps ?? [])}`;
      hookCallbacks.set(key, fn);
      return fn;
    },
    useEffect() {},
  };

  let sessaoRefresh = null;
  let sessaoPerfil = null;
  const cofreStore = new Map();

  const authMod = load('state/auth.ts', {
    'expo-local-authentication': {
      hasHardwareAsync: async () => false,
      isEnrolledAsync: async () => false,
      authenticateAsync: async () => ({ success: false }),
    },
    '@/utils/alarms': {
      cancelarAlarmesDiarios: async () => {},
    },
    react: ReactMock,
    'react-native': {
      Platform: { OS: 'android' },
      AppState: { addEventListener: () => ({ remove: () => {} }) },
    },
    '@/services/api': {
      VERSAO_TERMO_LGPD: '2026-04-v1',
      ErroApi: class ErroApi extends Error {
        constructor(message, status) {
          super(message);
          this.status = status;
        }
      },
      atualizarConsentimento: async () => ({ registrado: true, versao_termo: '2026-04-v1', escopo_ia_externa: false }),
      cadastrarConta: async () => ({ access_token: 'acc-1', refresh_token: 'ref-1' }),
      configurarAutenticacao: () => {},
      consultarConsentimento: async () => ({
        registrado: true,
        versao_termo: '2026-04-v1',
        consentido_em: '2026-12-14T00:00:00Z',
        escopo_ia_externa: false,
        revogado_em: null,
      }),
      entrarConta: async () => ({ access_token: 'acc-2', refresh_token: 'ref-2' }),
      renovarSessao: async () => ({ access_token: 'acc-3', refresh_token: 'ref-3' }),
      sairConta: async () => {},
    },
    '@/services/sessao': {
      sessao: {
        lerRefresh: async () => sessaoRefresh,
        salvarRefresh: async (t) => {
          sessaoRefresh = t;
        },
        lerPerfil: async () => sessaoPerfil,
        salvarPerfil: async (p) => {
          sessaoPerfil = p;
        },
        limpar: async () => {
          sessaoRefresh = null;
          sessaoPerfil = null;
        },
      },
      cofre: {
        ler: async (cpf, chave = 'dados') => cofreStore.get(`${cpf.replace(/\D/g, '')}:${chave}`) ?? null,
        salvar: async (cpf, valor, chave = 'dados') => {
          cofreStore.set(`${cpf.replace(/\D/g, '')}:${chave}`, valor);
        },
      },
    },
    '@/state/dados': {
      mesclarPreferenciasCadastro: (x) => x,
    },
    '@/utils/territorio': territorio,
  });

  function renderAuth() {
    hookIdx = 0;
    hookRefIdx = 0;
    hookCallbacks = new Map();
    return authMod.useAutenticacao();
  }

  let h = renderAuth();
  const rCad = await h.cadastrar(
    {
      nomeCompleto: 'Maria Silva',
      cpf: '123.456.789-01',
      cep: '72225-000',
      regiaoAdministrativa: 'Ceilândia',
      ubsReferencia: 'UBS 2 de Ceilândia',
      ubsCnes: '0010500',
      criterioTerritorial: 'referencia_territorial',
      ubs: 'UBS 2 de Ceilândia',
    },
    'SenhaForte1!',
  );
  assert.equal(rCad.ok, true);

  h = renderAuth();
  assert.equal(h.usuario.cep, '72225-000');
  assert.equal(h.usuario.regiaoAdministrativa, 'Ceilândia');
  assert.equal(h.usuario.ubsCnes, '0010500');

  const rUpd = await h.atualizarTerritorio({
    cep: '72110-100',
    regiaoAdministrativa: 'Taguatinga',
    ubsReferencia: 'UBS 1 de Taguatinga',
    ubsCnes: '0010999',
    ubsEndereco: 'QNA 10',
    subarea: 'QNA',
    criterioTerritorial: 'sugestao_territorial',
  });
  assert.equal(rUpd.ok, true);

  h = renderAuth();
  assert.equal(h.usuario.cep, '72110-100');
  assert.equal(h.usuario.ubsReferencia, 'UBS 1 de Taguatinga');

  await h.sair();
  h = renderAuth();
  assert.equal(h.usuario, null);
  assert.equal(sessaoPerfil, null);

  const rLogin = await h.entrar('123.456.789-01', 'SenhaForte1!');
  assert.equal(rLogin.ok, true);

  h = renderAuth();
  assert.equal(h.usuario.cep, '72110-100');
  assert.equal(h.usuario.regiaoAdministrativa, 'Taguatinga');
  assert.equal(h.usuario.ubsReferencia, 'UBS 1 de Taguatinga');
  assert.equal(h.usuario.ubs, 'UBS 1 de Taguatinga');
  assert.equal(h.usuario.ubsCnes, '0010999');
  assert.equal(h.usuario.ubsEndereco, 'QNA 10');
  assert.equal(h.usuario.subarea, 'QNA');
  assert.equal(h.usuario.criterioTerritorial, 'sugestao_territorial');
  assert.equal(h.usuario.cidade, 'Taguatinga, DF');
});

test('Onda 2 mobile sources: cadastro sem UBS fixa, seletor CEP/UBS, perfil e leitor PDF', () => {
  const srcRoot = process.env.REMEDIA_TEST_SOURCE ?? path.join(__dirname, '../src');
  const ler = (rel) => fs.readFileSync(path.join(srcRoot, rel), 'utf8');

  const cadastro = ler('app/(auth)/cadastro.tsx');
  assert.ok(!/UBS 1 - Asa Sul|UBS 2 - Asa Norte|UBS 1 - Cruzeiro|UBS 3 - Lago Sul/.test(cadastro));
  assert.ok(cadastro.includes('CepUbsPicker'));
  assert.ok(cadastro.includes('ubsReferencia:'));
  assert.ok(cadastro.includes('regiaoAdministrativa:'));
  assert.ok(cadastro.includes('criterioTerritorial:'));

  const selector = ler('components/territorio/cep-ubs-selector.tsx');
  assert.ok(selector.includes('lookupCep'));
  assert.ok(selector.includes('descreverCriterioTerritorial'));
  assert.ok(selector.includes('ORIENTACAO_UBS_REFERENCIA'));
  assert.ok(selector.includes('Próxima ao CEP'));
  assert.ok(selector.includes('AbortController'));
  assert.ok(!/boxShadow\s*:/.test(selector));

  const perfil = ler('app/perfil.tsx');
  assert.ok(perfil.includes('atualizarTerritorio'));
  assert.ok(perfil.includes('extrairContextoTerritorial'));
  assert.ok(perfil.includes('CepUbsPicker'));

  const inicio = ler('app/(tabs)/inicio.tsx');
  assert.ok(inicio.includes('extrairContextoTerritorial'));

  const leitorPdf = ler('components/receita/leitor-pdf.tsx');
  assert.ok(leitorPdf.includes('extrairContextoTerritorial'));
  assert.ok(leitorPdf.includes('regiao_administrativa'));
});

test('Onda 3 territorio: montagem de parâmetros, fallback RA vs km e deduplicação na paginação', () => {
  const t = load('utils/territorio.ts');

  // Modo 5 km envia cep + raio_km e omite ra.
  assert.deepStrictEqual(
    JSON.parse(
      JSON.stringify(
        t.montarParamsBuscaFarmacias({
          modo: '5',
          cep: '72225-000',
          raResolvida: 'Ceilândia',
          raPerfil: 'Ceilândia',
          rede: 'todas',
        }),
      ),
    ),
    {
      cep: '72225-000',
      raio_km: 5,
      rede: 'todas',
      limite: 12,
    },
  );

  // Toda a RA com CEP editado NUNCA mistura RA do perfil quando CEP não resolveu RA.
  assert.equal(
    t.montarParamsBuscaFarmacias({
      modo: 'ra',
      cep: '71900-000',
      raResolvida: '',
      raPerfil: 'Ceilândia',
      rede: 'todas',
    }),
    null,
  );

  // Toda a RA com CEP editado e RA resolvida usa exclusivamente a RA resolvida e omite raio_km.
  assert.deepStrictEqual(
    JSON.parse(
      JSON.stringify(
        t.montarParamsBuscaFarmacias({
          modo: 'ra',
          cep: '71900-000',
          raResolvida: 'Águas Claras',
          raPerfil: 'Ceilândia',
          rede: 'pfpb',
        }),
      ),
    ),
    {
      ra: 'Águas Claras',
      cep: '71900-000',
      rede: 'pfpb',
      limite: 12,
    },
  );

  // Toda a RA com CEP vazio usa a RA do perfil.
  assert.deepStrictEqual(
    JSON.parse(
      JSON.stringify(
        t.montarParamsBuscaFarmacias({
          modo: 'ra',
          cep: '',
          raPerfil: 'Ceilândia',
          rede: 'sus_df',
        }),
      ),
    ),
    {
      ra: 'Ceilândia',
      rede: 'sus_df',
      limite: 12,
    },
  );

  // Todo o DF omite cep, ra e raio_km.
  assert.deepStrictEqual(
    JSON.parse(
      JSON.stringify(
        t.montarParamsBuscaFarmacias({
          modo: 'df',
          cep: '72225-000',
          raResolvida: 'Ceilândia',
          raPerfil: 'Ceilândia',
          rede: 'todas',
          q: 'UBS',
          offset: 12,
        }),
      ),
    ),
    {
      rede: 'todas',
      q: 'UBS',
      offset: 12,
      limite: 12,
    },
  );

  // Fallback para RA em CEP sem coordenadas nunca pode afirmar "Até 5 km".
  const fallback = t.descreverEscopoAplicado({
    escopoAplicado: 'ra',
    raioAplicado: null,
    ra: 'Planaltina',
    modoSolicitado: '5',
  });
  assert.equal(fallback.alertaFallbackRa, true);
  assert.ok(!/5\s*km/i.test(fallback.titulo));
  assert.ok(fallback.titulo.includes('Planaltina'));

  const perimetro = t.descreverEscopoAplicado({
    escopoAplicado: 'perimetro',
    raioAplicado: 2,
    ra: 'Asa Sul',
    modoSolicitado: '2',
  });
  assert.equal(perimetro.alertaFallbackRa, false);
  assert.ok(perimetro.titulo.includes('2 km'));

  // Paginação página 1 + página 2 sem duplicatas.
  const pagina1 = [
    { cnes: '1', name: 'UBS 1', rede: 'sus_df' },
    { cnes: '', establishment_id: 'pfpb-1', name: 'Drogaria A', rede: 'pfpb' },
  ];
  const pagina2 = [
    { cnes: '', establishment_id: 'pfpb-1', name: 'Drogaria A', rede: 'pfpb' },
    { cnes: '', establishment_id: 'pfpb-2', name: 'Drogaria B', rede: 'pfpb' },
  ];
  const combinada = t.mesclarFarmaciasSemDuplicatas(pagina1, pagina2);
  assert.equal(combinada.length, 3);
  assert.deepStrictEqual(
    Array.from(combinada.map((x) => x.name)),
    ['UBS 1', 'Drogaria A', 'Drogaria B'],
  );
});

test('Onda 3 mobile source: farmacias.tsx com CEP editável, orientação (i), rede, badges e paginação', () => {
  const srcRoot = process.env.REMEDIA_TEST_SOURCE ?? path.join(__dirname, '../src');
  const farmacias = fs.readFileSync(path.join(srcRoot, 'app/(tabs)/farmacias.tsx'), 'utf8');

  assert.ok(farmacias.includes('Perímetro por CEP (DF)'));
  assert.ok(farmacias.includes('Do seu cadastro'));
  assert.ok(farmacias.includes('Usar meu CEP'));
  assert.ok(farmacias.includes('ORIENTACAO_UBS_REFERENCIA'));
  assert.ok(farmacias.includes('Toda a RA'));
  assert.ok(farmacias.includes('Todo o DF'));
  assert.ok(farmacias.includes("label: 'Todas'"));
  assert.ok(farmacias.includes("label: 'UBS'"));
  assert.ok(farmacias.includes("label: 'Farmácia Popular'"));
  assert.ok(farmacias.includes("label: 'Alto Custo'"));
  assert.ok(farmacias.includes('Sem estoque em tempo real'));
  assert.ok(farmacias.includes('Coordenada verificada'));
  assert.ok(farmacias.includes('Coordenada não verificada'));
  assert.ok(farmacias.includes('Sua UBS'));
  assert.ok(farmacias.includes('Como chegar'));
  assert.ok(farmacias.includes('Buscar no mapa'));
  assert.ok(farmacias.includes('Carregar mais'));
  assert.ok(farmacias.includes('AbortController'));
  assert.ok(!/boxShadow\s*:/.test(farmacias));
});

test('Filtro UBS vs Farmácia Popular e ajustes do emulador Android', () => {
  const t = load('utils/territorio.ts');
  assert.deepStrictEqual(
    JSON.parse(
      JSON.stringify(
        t.montarParamsBuscaFarmacias({
          modo: '5',
          cep: '72220-120',
          filtro: 'ubs',
        }),
      ),
    ),
    {
      cep: '72220-120',
      raio_km: 5,
      rede: 'sus_df',
      tipo_sus: 'ubs',
      limite: 12,
    },
  );
  assert.deepStrictEqual(
    JSON.parse(
      JSON.stringify(
        t.montarParamsBuscaFarmacias({
          modo: 'df',
          cep: '72220-120',
          filtro: 'pfpb',
        }),
      ),
    ),
    {
      rede: 'pfpb',
      limite: 12,
    },
  );
  assert.deepStrictEqual(
    JSON.parse(
      JSON.stringify(
        t.montarParamsBuscaFarmacias({
          modo: 'ra',
          cep: '',
          raPerfil: 'Taguatinga',
          filtro: 'alto_custo',
        }),
      ),
    ),
    {
      ra: 'Taguatinga',
      rede: 'sus_df',
      tipo_sus: 'alto_custo',
      limite: 12,
    },
  );

  const srcRoot = process.env.REMEDIA_TEST_SOURCE ?? path.join(__dirname, '../src');
  const ler = (rel) => fs.readFileSync(path.join(srcRoot, rel), 'utf8');
  assert.ok(ler('app/(tabs)/zelo.tsx').includes("Platform.OS === 'ios' ? 'padding' : undefined"));
  assert.ok(ler('app/perfil.tsx').includes('flex-row flex-wrap items-center justify-between'));
  assert.ok(ler('components/chat/guidance-blocks.tsx').includes('Situação de Estoque UBS (REME-DF)'));
  assert.ok(ler('app/(auth)/cadastro.tsx').includes('scrollRef.current?.scrollTo'));
});

test('Onda 4 mobile sources: unificação RemedIA em zelo.tsx e GuidanceBlocksList epistemológico', () => {
  const srcRoot = process.env.REMEDIA_TEST_SOURCE ?? path.join(__dirname, '../src');
  const ler = (rel) => fs.readFileSync(path.join(srcRoot, rel), 'utf8');

  const zelo = ler('app/(tabs)/zelo.tsx');
  assert.ok(zelo.includes('RemedIAScreen'));
  assert.ok(zelo.includes('AvatarRemedIA'));
  assert.ok(zelo.includes('BolhaRemedIA'));
  assert.ok(zelo.includes('graphic_eq'));
  assert.ok(zelo.includes('gradients.brandCard'));
  assert.ok(zelo.includes('GuidanceBlocksList'));
  assert.ok(zelo.includes('canaisApoioParaResposta'));
  assert.ok(zelo.includes('extrairContextoTerritorial'));
  assert.ok(zelo.includes('regiao_administrativa'));
  assert.ok(!/AvatarZelo|BolhaZelo|icon="spa"|icon = 'spa'/.test(zelo));
  assert.ok(!/boxShadow\s*:/.test(zelo));

  const blocks = ler('components/chat/guidance-blocks.tsx');
  assert.ok(blocks.includes('COBERTURA_NORMATIVA'));
  assert.ok(blocks.includes('NORMAS_E_DOCUMENTACAO'));
  assert.ok(blocks.includes('ESTOQUE_TEMPORAL'));
  assert.ok(blocks.includes('REDE_CREDENCIADA_PFPB'));
  assert.ok(blocks.includes('UNIDADES_TERRITORIAIS'));
  assert.ok(blocks.includes('rotuloStatusEstoqueOwa'));
  assert.ok(blocks.includes('payload.suppressed'));
  assert.ok(blocks.includes('item_updated_at_utc'));
  assert.ok(blocks.includes('panel_updated_at_utc'));
  assert.ok(blocks.includes('Sem estoque em tempo real'));
  assert.ok(blocks.includes('Coordenada verificada'));
  assert.ok(blocks.includes('Coordenada não verificada'));
  assert.ok(blocks.includes('ehUbsDoUsuario'));
  assert.ok(blocks.includes('Sua UBS'));
  assert.ok(!/sem estoque|em falta/i.test(blocks.replace(/Sem estoque em tempo real/g, '')));
  assert.ok(!/boxShadow\s*:/.test(blocks));
});
