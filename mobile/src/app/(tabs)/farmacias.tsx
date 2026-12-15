import { useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Linking, Pressable, TextInput, View } from 'react-native';

import { Vazio } from '@/components/layout/form-screen';
import { Screen } from '@/components/layout/screen';
import { Icon } from '@/components/ui/icon';
import { Button, Pill } from '@/components/ui/primitives';
import { maskCep } from '@/components/ui/text-field';
import { Txt } from '@/components/ui/txt';
import {
  ErroApi,
  fetchNearbyPharmacies,
  lookupCep,
  type NearbyScopeApplied,
  type PharmacyLocationDTO,
} from '@/services/api';
import { useApp } from '@/state/app-state';
import { accentBorder, shadow } from '@/theme/shadows';
import { colors } from '@/theme/tokens';
import { abrirRota } from '@/utils/maps';
import {
  cepPertenceAoDf,
  coordenadaVerificada,
  descreverEscopoAplicado,
  ehUbsDoUsuario,
  extrairContextoTerritorial,
  type FiltroTipoFarmacia,
  formatarCep,
  limparCep,
  mesclarFarmaciasSemDuplicatas,
  type ModoBuscaFarmacia,
  montarParamsBuscaFarmacias,
  ORIENTACAO_UBS_REFERENCIA,
  RAIOS_PERIMETRO_KM,
  temEstoqueTempoReal,
} from '@/utils/territorio';

const LIMITE_PAGINA = 12;

/** Encurta o tipo do cadastro oficial para caber na pílula. */
function tipoCurto(tipo: string): string {
  if (/alto custo|especializado/i.test(tipo)) return 'Alto Custo';
  if (/básica|ubs/i.test(tipo)) return 'Farmácia de UBS';
  if (/secundária/i.test(tipo)) return 'Atenção Secundária';
  return tipo;
}

const DOCUMENTOS = [
  { icon: 'assignment_turned_in', titulo: 'Receita médica válida (SUS ou particular)', texto: 'Emitida há no máximo 180 dias' },
  { icon: 'badge', titulo: 'Documento com foto e CPF (RG, CNH)', texto: 'Físico ou digital oficial' },
  { icon: 'credit_card', titulo: 'Cartão Nacional de Saúde (CNS)', texto: 'Disponível também no app SUS Digital' },
];

const FILTROS_TIPO: { id: FiltroTipoFarmacia; label: string; icon: string }[] = [
  { id: 'todas', label: 'Todas', icon: 'apps' },
  { id: 'ubs', label: 'UBS', icon: 'local_hospital' },
  { id: 'pfpb', label: 'Farmácia Popular', icon: 'local_pharmacy' },
  { id: 'alto_custo', label: 'Alto Custo', icon: 'medication' },
];

function abrirDestinoMapa(f: PharmacyLocationDTO, verifCoord: boolean) {
  if (verifCoord && f.google_maps_url) {
    Linking.openURL(f.google_maps_url).catch(() => abrirRota(f.address));
    return;
  }
  abrirRota(`${f.name}, ${f.address}`);
}

function FarmaciaCard({ f, suaUbs }: { f: PharmacyLocationDTO; suaUbs: boolean }) {
  const ehPfpb = f.rede === 'pfpb';
  const verifCoord = coordenadaVerificada(f);
  const estoqueReal = temEstoqueTempoReal(f);
  const metaLocal = [
    f.ra_canonica || f.neighborhood_or_ra,
    f.cep ? `CEP ${formatarCep(f.cep)}` : '',
  ]
    .filter(Boolean)
    .join(' • ');
  const telefoneDigitos = f.phone ? f.phone.replace(/[^\d+]/g, '') : '';

  return (
    <View
      className="gap-3 overflow-hidden rounded-xl bg-surface-container-lowest p-4"
      style={[suaUbs ? shadow.lg : shadow.sm, accentBorder(suaUbs ? 0.35 : 0.2)]}>
      <View className="flex-row items-start justify-between gap-2">
        <View className="flex-1 gap-1.5">
          <View className="flex-row flex-wrap items-center gap-1.5">
            <Pill
              label={ehPfpb ? 'Farmácia Popular' : 'SUS-DF'}
              tone={ehPfpb ? 'info' : 'success'}
            />
            {!ehPfpb && !!f.pharmacy_type && (
              <Pill
                label={tipoCurto(f.pharmacy_type)}
                tone={/alto custo|especializado/i.test(f.pharmacy_type) ? 'gold' : 'neutral'}
              />
            )}
            {suaUbs && <Pill label="Sua UBS" tone="primary" />}
          </View>

          <Txt v="title-md" w="bold" className="text-primary">
            {f.name}
          </Txt>

          {!!f.address && (
            <Txt v="body-sm" className="text-on-surface-variant" numberOfLines={2}>
              {f.address}
            </Txt>
          )}
          {!!metaLocal && (
            <Txt v="label-sm" className="text-on-surface-variant">
              {metaLocal}
            </Txt>
          )}
        </View>

        {f.distance_km != null && (
          <Txt v="title-md" className="text-primary">
            {f.distance_km < 1 ? `${Math.round(f.distance_km * 1000)} m` : `${f.distance_km.toFixed(1)} km`}
          </Txt>
        )}
      </View>

      <View className="flex-row flex-wrap gap-1.5">
        <Pill
          label={estoqueReal ? 'Estoque em tempo real' : 'Sem estoque em tempo real'}
          tone={estoqueReal ? 'success' : 'warning'}
        />
        <Pill
          label={verifCoord ? 'Coordenada verificada' : 'Coordenada não verificada'}
          tone={verifCoord ? 'success' : 'neutral'}
        />
      </View>

      {!!f.source_declared_updated_at && (
        <Txt v="label-sm" className="text-on-surface-variant">
          Referência declarada pela fonte: {f.source_declared_updated_at}
        </Txt>
      )}

      <View className="flex-row flex-wrap gap-2">
        <Button
          label={verifCoord ? 'Como chegar' : 'Buscar no mapa'}
          icon={verifCoord ? 'directions' : 'search'}
          variant={verifCoord ? 'primary' : 'surface'}
          className="flex-1"
          onPress={() => abrirDestinoMapa(f, verifCoord)}
        />
        {!!telefoneDigitos && (
          <Button
            label="Ligar"
            icon="call"
            variant="surface"
            onPress={() => Linking.openURL(`tel:${telefoneDigitos}`)}
          />
        )}
      </View>
    </View>
  );
}

export default function Farmacias() {
  const { usuario } = useApp();
  const territorio = extrairContextoTerritorial(usuario);
  const cepPerfilDigitos = limparCep(territorio.cep);

  const [perfilCepAnterior, setPerfilCepAnterior] = useState(cepPerfilDigitos);
  const [cepAlteradoManual, setCepAlteradoManual] = useState(false);
  const [cepInput, setCepInput] = useState(territorio.cep);
  const [modo, setModo] = useState<ModoBuscaFarmacia>(
    cepPertenceAoDf(territorio.cep) ? '5' : territorio.regiao_administrativa ? 'ra' : 'df',
  );
  const [filtro, setFiltro] = useState<FiltroTipoFarmacia>('todas');
  const [busca, setBusca] = useState('');
  const [mostrarInfo, setMostrarInfo] = useState(false);

  const [raResolvida, setRaResolvida] = useState<{ cep: string; ra: string } | null>(null);
  const [carregandoRaCep, setCarregandoRaCep] = useState(false);
  const [erroRaCep, setErroRaCep] = useState('');

  const [lista, setLista] = useState<PharmacyLocationDTO[]>([]);
  const [total, setTotal] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [nextOffset, setNextOffset] = useState<number | null>(null);
  const [escopoResposta, setEscopoResposta] = useState<NearbyScopeApplied | null>(null);
  const [raioAplicado, setRaioAplicado] = useState<number | null>(null);
  const [raResposta, setRaResposta] = useState('');
  const [atualizacao, setAtualizacao] = useState<string | null>(null);
  const [carregando, setCarregando] = useState(true);
  const [carregandoMais, setCarregandoMais] = useState(false);
  const [erro, setErro] = useState<string | null>(null);

  const reqSeqRef = useRef(0);
  const loadMoreAbortRef = useRef<AbortController | null>(null);

  // Mantém CEP sincronizado se o perfil for atualizado na aba Perfil sem edição local em andamento.
  if (perfilCepAnterior !== cepPerfilDigitos) {
    setPerfilCepAnterior(cepPerfilDigitos);
    if (!cepAlteradoManual) {
      setCepInput(territorio.cep);
      setRaResolvida(null);
      setErroRaCep('');
    }
  }

  const cepDigitos = limparCep(cepInput);
  const temCepDfValido = cepDigitos.length === 8 && cepPertenceAoDf(cepDigitos);
  const ehCepDoCadastro = Boolean(cepPerfilDigitos && cepDigitos === cepPerfilDigitos);
  const erroCepFormato =
    cepDigitos.length === 8 && !cepPertenceAoDf(cepDigitos)
      ? 'Informe um CEP do Distrito Federal (faixas 70000-000 a 73699-999).'
      : '';

  const raEfetivaParaModoRa =
    cepDigitos.length === 0
      ? territorio.regiao_administrativa
      : ehCepDoCadastro && territorio.regiao_administrativa
        ? territorio.regiao_administrativa
        : raResolvida?.cep === cepDigitos
          ? raResolvida.ra
          : '';

  const podeUsarPerimetro = temCepDfValido;
  const podeUsarRa = Boolean(raEfetivaParaModoRa);

  // Resolve a Região Administrativa do CEP editado via GET /api/v1/locations/cep.
  useEffect(() => {
    if (!temCepDfValido || (ehCepDoCadastro && Boolean(territorio.regiao_administrativa))) {
      return;
    }

    const controller = new AbortController();
    let ativo = true;

    const timer = setTimeout(() => {
      if (!ativo) return;
      setCarregandoRaCep(true);
      setErroRaCep('');

      void lookupCep(cepDigitos, undefined, controller.signal)
        .then((res) => {
          if (!ativo) return;
          setCarregandoRaCep(false);
          if (res.ra_canonica?.trim()) {
            setRaResolvida({ cep: cepDigitos, ra: res.ra_canonica.trim() });
            setErroRaCep('');
          } else {
            setRaResolvida(null);
            setErroRaCep('CEP sem Região Administrativa identificada para o filtro "Toda a RA".');
          }
        })
        .catch((err) => {
          if (!ativo) return;
          if (err && typeof err === 'object' && 'name' in err && err.name === 'AbortError') {
            return;
          }
          setCarregandoRaCep(false);
          setRaResolvida(null);
          if (err instanceof ErroApi && (err.status === 404 || err.status === 400)) {
            setErroRaCep('CEP não localizado na base do DF; "Toda a RA" indisponível para este CEP.');
          } else {
            setErroRaCep('Não foi possível resolver a RA deste CEP agora.');
          }
        });
    }, 250);

    return () => {
      ativo = false;
      clearTimeout(timer);
      controller.abort();
    };
  }, [cepDigitos, ehCepDoCadastro, temCepDfValido, territorio.regiao_administrativa]);

  // Busca inicial de farmácias com AbortController + sequência monotônica.
  useEffect(() => {
    const params = montarParamsBuscaFarmacias({
      modo,
      cep: cepInput,
      raResolvida: raEfetivaParaModoRa,
      raPerfil: territorio.regiao_administrativa,
      filtro,
      q: busca,
      offset: 0,
      limite: LIMITE_PAGINA,
    });

    loadMoreAbortRef.current?.abort();
    loadMoreAbortRef.current = null;

    const controller = new AbortController();
    let ativo = true;

    const timer = setTimeout(() => {
      if (!ativo) return;
      const seq = ++reqSeqRef.current;

      if (!params) {
        setCarregando(false);
        setCarregandoMais(false);
        setLista([]);
        setTotal(0);
        setHasMore(false);
        setNextOffset(null);
        setEscopoResposta(null);
        setRaioAplicado(null);
        setRaResposta('');
        setErro(null);
        return;
      }

      setCarregando(true);
      setCarregandoMais(false);
      setErro(null);

      void fetchNearbyPharmacies(params, undefined, controller.signal)
        .then((r) => {
          if (!ativo || seq !== reqSeqRef.current) return;
          setLista(r.items);
          setTotal(r.total);
          setHasMore(Boolean(r.has_more && r.next_offset != null));
          setNextOffset(r.next_offset ?? null);
          setEscopoResposta(r.escopo_aplicado ?? null);
          setRaioAplicado(r.raio_km_aplicado ?? null);
          setRaResposta(r.ra ?? '');
          setAtualizacao(r.update_schedule ?? null);
          setCarregando(false);
        })
        .catch((e) => {
          if (!ativo || seq !== reqSeqRef.current) return;
          if (e && typeof e === 'object' && 'name' in e && e.name === 'AbortError') {
            return;
          }
          setLista([]);
          setTotal(0);
          setHasMore(false);
          setNextOffset(null);
          setCarregando(false);
          setErro(
            e instanceof ErroApi && e.status === 429
              ? 'Muitas buscas seguidas. Espere um minuto.'
              : 'Não foi possível buscar agora. Confira a internet e tente de novo.',
          );
        });
    }, 300);

    return () => {
      ativo = false;
      clearTimeout(timer);
      controller.abort();
    };
  }, [busca, cepInput, filtro, modo, raEfetivaParaModoRa, territorio.regiao_administrativa]);

  function invalidarListaParaNovaBusca() {
    reqSeqRef.current += 1;
    loadMoreAbortRef.current?.abort();
    loadMoreAbortRef.current = null;
    setLista([]);
    setTotal(0);
    setHasMore(false);
    setNextOffset(null);
    setCarregandoMais(false);
    setErro(null);
  }

  function onCepChange(texto: string) {
    const formatado = maskCep(texto);
    setCepAlteradoManual(true);
    setCepInput(formatado);
    setRaResolvida(null);
    setErroRaCep('');
    setCarregandoRaCep(false);
    invalidarListaParaNovaBusca();
  }

  function usarMeuCep() {
    setCepAlteradoManual(false);
    setCepInput(territorio.cep);
    setRaResolvida(null);
    setErroRaCep('');
    setCarregandoRaCep(false);
    if (cepPertenceAoDf(territorio.cep) && modo !== '2' && modo !== '5' && modo !== '10' && modo !== 'ra') {
      setModo('5');
    }
    invalidarListaParaNovaBusca();
  }

  function onSelectModo(proximo: ModoBuscaFarmacia) {
    setModo(proximo);
    invalidarListaParaNovaBusca();
  }

  function onSelectFiltro(proximo: FiltroTipoFarmacia) {
    setFiltro(proximo);
    invalidarListaParaNovaBusca();
  }

  async function carregarMais() {
    if (!hasMore || nextOffset == null || carregando || carregandoMais) return;
    const params = montarParamsBuscaFarmacias({
      modo,
      cep: cepInput,
      raResolvida: raEfetivaParaModoRa,
      raPerfil: territorio.regiao_administrativa,
      filtro,
      q: busca,
      offset: nextOffset,
      limite: LIMITE_PAGINA,
    });
    if (!params) return;

    const seq = reqSeqRef.current;
    loadMoreAbortRef.current?.abort();
    const controller = new AbortController();
    loadMoreAbortRef.current = controller;
    setCarregandoMais(true);

    try {
      const r = await fetchNearbyPharmacies(params, undefined, controller.signal);
      if (seq !== reqSeqRef.current) return;
      setLista((atual) => mesclarFarmaciasSemDuplicatas(atual, r.items));
      setTotal(r.total);
      setHasMore(Boolean(r.has_more && r.next_offset != null));
      setNextOffset(r.next_offset ?? null);
      setAtualizacao(r.update_schedule ?? null);
    } catch (e) {
      if (e && typeof e === 'object' && 'name' in e && e.name === 'AbortError') {
        return;
      }
      if (seq === reqSeqRef.current) {
        setErro('Não foi possível carregar mais resultados agora.');
      }
    } finally {
      if (seq === reqSeqRef.current) {
        setCarregandoMais(false);
      }
    }
  }

  const ESCOPOS: { id: ModoBuscaFarmacia; label: string; disabled: boolean }[] = [
    ...RAIOS_PERIMETRO_KM.map((km) => ({
      id: String(km) as ModoBuscaFarmacia,
      label: `${km} km`,
      disabled: !podeUsarPerimetro,
    })),
    { id: 'ra', label: 'Toda a RA', disabled: !podeUsarRa },
    { id: 'df', label: 'Todo o DF', disabled: false },
  ];

  const aguardandoCepParaBusca =
    (modo === '2' || modo === '5' || modo === '10') && !temCepDfValido;
  const aguardandoRaParaBusca = modo === 'ra' && !podeUsarRa;

  const infoEscopo = descreverEscopoAplicado({
    escopoAplicado: escopoResposta,
    raioAplicado,
    ra: raResposta,
    modoSolicitado: modo,
  });

  return (
    <Screen>
      {/* Título */}
      <View className="gap-2">
        <Pill label="SUS-DF e Farmácia Popular" upper className="bg-surface-container-high" />
        <Txt v="headline-lg-mobile" className="text-primary">
          Onde retirar
        </Txt>
        <Txt v="body-sm" className="text-on-surface-variant">
          Busque unidades da Secretaria de Saúde do DF e farmácias credenciadas no Programa Farmácia Popular (PFPB).
        </Txt>
      </View>

      {/* Bloco Perímetro por CEP (DF) */}
      <View className="gap-3 rounded-xl bg-surface-container-lowest p-4" style={shadow.sm}>
        <View className="flex-row flex-wrap items-center justify-between gap-2">
          <View className="flex-row items-center gap-1.5">
            <Icon name="pin_drop" size={18} color="primary" />
            <Txt v="label-lg" className="text-primary">
              Perímetro por CEP (DF)
            </Txt>
          </View>
          <View className="flex-row items-center gap-1.5">
            {ehCepDoCadastro && <Pill label="Do seu cadastro" tone="info" />}
            {!ehCepDoCadastro && !!cepPerfilDigitos && (
              <Pressable
                accessibilityRole="button"
                hitSlop={6}
                onPress={usarMeuCep}
                className="active:opacity-75">
                <Pill label="Usar meu CEP" tone="primary" />
              </Pressable>
            )}
            <Pressable
              accessibilityRole="button"
              accessibilityLabel="Orientação sobre UBS de referência"
              hitSlop={8}
              onPress={() => setMostrarInfo((v) => !v)}
              className="h-7 w-7 items-center justify-center rounded-full bg-surface-container active:opacity-75">
              <Icon name="info" size={16} color="primary" />
            </Pressable>
          </View>
        </View>

        {mostrarInfo && (
          <View className="rounded-xl border border-primary/20 bg-primary-fixed/40 p-3">
            <Txt v="body-sm" className="text-on-surface">
              {ORIENTACAO_UBS_REFERENCIA}
            </Txt>
          </View>
        )}

        <View className="h-12 flex-row items-center rounded-xl bg-surface-container-low pl-3 pr-2.5">
          <Icon name="location_on" size={18} color="primary" />
          <TextInput
            accessibilityLabel="CEP para busca de farmácias"
            value={cepInput}
            onChangeText={onCepChange}
            placeholder="70000-000"
            placeholderTextColor={colors['on-surface-variant']}
            keyboardType="number-pad"
            maxLength={9}
            className="h-full flex-1 px-2.5 font-sans text-body-md text-primary"
          />
          {cepInput ? (
            <Pressable
              accessibilityRole="button"
              accessibilityLabel="Limpar CEP"
              hitSlop={8}
              onPress={() => onCepChange('')}>
              <Icon name="close" size={18} color="on-surface-variant" />
            </Pressable>
          ) : null}
        </View>

        {!!erroCepFormato && (
          <Txt v="label-sm" className="text-error">
            {erroCepFormato}
          </Txt>
        )}
        {carregandoRaCep && (
          <View className="flex-row items-center gap-2">
            <ActivityIndicator size="small" color={colors.primary} />
            <Txt v="label-sm" className="text-on-surface-variant">
              Identificando Região Administrativa do CEP...
            </Txt>
          </View>
        )}
        {!carregandoRaCep && !!erroRaCep && (
          <Txt v="label-sm" className="text-tertiary">
            {erroRaCep}
          </Txt>
        )}
        {!carregandoRaCep && !erroRaCep && !!raEfetivaParaModoRa && (
          <Txt v="label-sm" className="text-on-surface-variant">
            RA para este filtro: <Txt v="label-sm" className="text-primary">{raEfetivaParaModoRa}</Txt>
          </Txt>
        )}

        {/* Seletor de raio / escopo */}
        <View className="flex-row flex-wrap gap-1.5">
          {ESCOPOS.map((item) => {
            const ativo = item.id === modo;
            return (
              <Pressable
                key={item.id}
                accessibilityRole="tab"
                accessibilityState={{ selected: ativo, disabled: item.disabled }}
                disabled={item.disabled}
                onPress={() => onSelectModo(item.id)}
                className={`rounded-full px-3 py-1.5 ${
                  ativo
                    ? 'bg-primary'
                    : item.disabled
                      ? 'border border-outline-variant/50 bg-surface-container-low opacity-40'
                      : 'bg-surface-container'
                }`}>
                <Txt
                  v="label-sm"
                  className={
                    ativo ? 'text-on-primary' : item.disabled ? 'text-outline' : 'text-on-surface-variant'
                  }>
                  {item.label}
                </Txt>
              </Pressable>
            );
          })}
        </View>
      </View>

      {/* Busca textual + Filtro de rede */}
      <View className="gap-2.5">
        <View
          className="h-14 flex-row items-center rounded-xl bg-surface-container-lowest pl-3.5 pr-2.5"
          style={shadow.sm}>
          <Icon name="search" size={20} color="on-tertiary-container" />
          <TextInput
            accessibilityLabel="Buscar farmácia"
            value={busca}
            onChangeText={setBusca}
            placeholder="Nome, endereço ou tipo de farmácia"
            placeholderTextColor={colors['on-surface-variant']}
            className="h-full flex-1 px-2.5 font-sans text-body-md text-primary"
          />
          {busca ? (
            <Pressable
              accessibilityRole="button"
              accessibilityLabel="Limpar busca"
              hitSlop={8}
              onPress={() => setBusca('')}>
              <Icon name="close" size={20} color="on-surface-variant" />
            </Pressable>
          ) : null}
        </View>

        <View className="flex-row flex-wrap gap-1.5">
          {FILTROS_TIPO.map((r) => {
            const ativo = r.id === filtro;
            return (
              <Pressable
                key={r.id}
                accessibilityRole="tab"
                accessibilityState={{ selected: ativo }}
                onPress={() => onSelectFiltro(r.id)}
                className={`flex-row items-center gap-1.5 rounded-full px-3 py-2 ${
                  ativo
                    ? 'border border-primary bg-primary-fixed/45'
                    : 'border border-outline-variant/40 bg-surface-container-lowest'
                }`}
                style={ativo ? shadow.sm : undefined}>
                <Icon name={r.icon} size={15} color={ativo ? 'primary' : 'on-surface-variant'} />
                <Txt
                  v="label-sm"
                  className={ativo ? 'text-primary' : 'text-on-surface-variant'}>
                  {r.label}
                </Txt>
              </Pressable>
            );
          })}
        </View>
      </View>

      {/* Lista */}
      <View className="gap-3.5">
        {aguardandoCepParaBusca && (
          <Vazio
            icon="pin_drop"
            titulo="Informe um CEP completo do DF"
            texto='Para buscar por raio (2 km, 5 km ou 10 km), digite os 8 dígitos do CEP ou selecione "Toda a RA" / "Todo o DF".'
          />
        )}

        {!aguardandoCepParaBusca && aguardandoRaParaBusca && (
          <Vazio
            icon="map"
            titulo={carregandoRaCep ? 'Identificando região do CEP...' : 'RA não identificada para este CEP'}
            texto={
              carregandoRaCep
                ? 'Aguarde um instante enquanto consultamos a Região Administrativa.'
                : 'Selecione "Todo o DF" ou informe um CEP válido do Distrito Federal.'
            }
          />
        )}

        {!aguardandoCepParaBusca && !aguardandoRaParaBusca && carregando && (
          <ActivityIndicator color={colors.primary} />
        )}

        {!aguardandoCepParaBusca && !aguardandoRaParaBusca && !carregando && erro && (
          <Vazio icon="cloud_off" titulo="Sem conexão com a RemedIA" texto={erro} />
        )}

        {!aguardandoCepParaBusca && !aguardandoRaParaBusca && !carregando && !erro && lista.length === 0 && (
          <Vazio
            icon="store"
            titulo="Nenhuma farmácia encontrada"
            texto={
              modo === 'df'
                ? 'Tente outra palavra na busca ou troque o filtro (UBS, Farmácia Popular, Todas).'
                : 'Tente ampliar o raio para 10 km, buscar em "Toda a RA", em "Todo o DF" ou trocar para "Todas".'
            }
          />
        )}

        {!aguardandoCepParaBusca && !aguardandoRaParaBusca && !carregando && !erro && lista.length > 0 && (
          <>
            {infoEscopo.alertaFallbackRa ? (
              <View className="flex-row items-start gap-2 rounded-xl border border-tertiary/30 bg-tertiary-fixed/40 p-3">
                <Icon name="info" size={18} color="tertiary" />
                <View className="flex-1 gap-0.5">
                  <Txt v="label-md" className="text-on-surface">
                    {infoEscopo.titulo}
                  </Txt>
                  <Txt v="body-sm" className="text-on-surface-variant">
                    Este CEP ainda não possui coordenada exata geocodificada; exibindo farmácias da região ({lista.length} de {total}).
                  </Txt>
                </View>
              </View>
            ) : (
              <Txt v="label-sm" className="text-on-surface-variant">
                {infoEscopo.titulo} • {lista.length} de {total} encontradas
              </Txt>
            )}

            {lista.map((f, i) => (
              <FarmaciaCard
                key={`${f.rede ?? 'sus_df'}:${f.establishment_id || f.cnes || f.name}:${i}`}
                f={f}
                suaUbs={f.rede !== 'pfpb' && ehUbsDoUsuario(f, territorio)}
              />
            ))}

            {hasMore && nextOffset != null && (
              <Button
                label={
                  carregandoMais
                    ? 'Carregando mais...'
                    : `Carregar mais (${Math.max(total - lista.length, 0)} restantes)`
                }
                icon="expand_more"
                variant="surface"
                disabled={carregandoMais}
                onPress={carregarMais}
              />
            )}
          </>
        )}

        {!carregando && atualizacao && (
          <Txt v="label-sm" w="medium" className="text-center text-on-surface-variant">
            Atualização da fonte: {atualizacao}
          </Txt>
        )}
      </View>

      {/* O que levar */}
      <View className="gap-3 rounded-xl bg-surface-container-high p-4" style={[shadow.sm, accentBorder(0.3)]}>
        <View className="flex-row items-center gap-2">
          <View className="h-8 w-8 items-center justify-center rounded-lg bg-primary">
            <Icon name="badge" size={18} color="primary-fixed" />
          </View>
          <View className="flex-1">
            <Txt v="title-md" w="bold" className="text-primary">
              O que levar para retirar de graça
            </Txt>
            <Txt v="label-sm" w="medium" className="text-on-surface-variant">
              Documentos obrigatórios na farmácia
            </Txt>
          </View>
        </View>
        {DOCUMENTOS.map((d) => (
          <View key={d.titulo} className="flex-row items-center gap-2.5 rounded-lg bg-surface-container-lowest p-2.5">
            <Icon name={d.icon} size={20} color="secondary" />
            <View className="flex-1">
              <Txt v="label-lg" className="text-primary">
                {d.titulo}
              </Txt>
              <Txt v="body-sm" className="text-on-surface-variant">
                {d.texto}
              </Txt>
            </View>
          </View>
        ))}
      </View>

      {/* Disque Saúde */}
      <View
        className="flex-row items-center justify-between rounded-xl bg-primary p-4"
        style={[shadow.lg, { borderWidth: 1, borderColor: 'rgba(167, 200, 255, 0.35)' }]}>
        <View className="flex-1 flex-row items-center gap-3">
          <View className="h-10 w-10 items-center justify-center rounded-full bg-primary-container">
            <Icon name="support_agent" size={22} color="secondary-fixed" />
          </View>
          <View className="flex-1">
            <Txt v="title-md" w="bold" className="text-on-primary">
              Disque Saúde 136
            </Txt>
            <Txt v="body-sm" className="text-primary-fixed">
              Canal oficial SUS • 24h
            </Txt>
          </View>
        </View>
        <Button label="Ligar" icon="call" variant="success" size="sm" onPress={() => Linking.openURL('tel:136')} />
      </View>
    </Screen>
  );
}
