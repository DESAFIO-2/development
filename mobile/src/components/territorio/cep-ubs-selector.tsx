import { useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Pressable, View } from 'react-native';

import { Icon } from '@/components/ui/icon';
import { Pill } from '@/components/ui/primitives';
import { maskCep, TextField } from '@/components/ui/text-field';
import { Txt } from '@/components/ui/txt';
import { ErroApi, lookupCep, type CepLookupResponseDTO, type UbsSugeridaDTO } from '@/services/api';
import { shadow } from '@/theme/shadows';
import { colors } from '@/theme/tokens';
import {
  cepPertenceAoDf,
  cepValido,
  type CriterioTerritorial,
  descreverCriterioTerritorial,
  formatarCep,
  limparCep,
  ORIENTACAO_UBS_REFERENCIA,
} from '@/utils/territorio';

export type SelecaoTerritorio = {
  cep: string;
  regiaoAdministrativa: string;
  ubsReferencia: string;
  ubsCnes: string;
  ubsEndereco: string;
  subarea: string;
  criterioTerritorial: CriterioTerritorial;
};

export type CepUbsPickerProps = {
  cep: string;
  onChangeCep: (cepFormatado: string) => void;
  selectedCnes?: string;
  selectedUbsName?: string;
  onSelect: (selecao: SelecaoTerritorio) => void;
  error?: string;
  manualRa?: string;
  manualUbs?: string;
  onChangeManualRa?: (ra: string) => void;
  onChangeManualUbs?: (ubs: string) => void;
};

function pillCriterio(criterio: CriterioTerritorial): {
  label: string;
  tone: 'success' | 'info' | 'warning' | 'neutral';
} {
  if (criterio === 'referencia_territorial') {
    return { label: 'Referência SES-DF', tone: 'success' };
  }
  if (criterio === 'cep_unidade') {
    return { label: 'CEP da UBS', tone: 'info' };
  }
  if (criterio === 'sugestao_territorial') {
    return { label: 'Confirmar UBS', tone: 'warning' };
  }
  return { label: 'Escolha manual', tone: 'neutral' };
}

function unitMatchesSelection(
  ubs: UbsSugeridaDTO,
  selectedCnes?: string,
  selectedUbsName?: string,
): boolean {
  if (selectedCnes && ubs.cnes === selectedCnes) return true;
  if (!selectedCnes && selectedUbsName) {
    return ubs.nome.trim().toLowerCase() === selectedUbsName.trim().toLowerCase();
  }
  return false;
}

/**
 * Seletor reutilizável de CEP + Região Administrativa + UBS de referência do DF.
 * Distingue referência territorial confirmada, CEP coincidente com unidade,
 * sugestão territorial para confirmação e fallback manual.
 */
export function CepUbsPicker({
  cep,
  onChangeCep,
  selectedCnes,
  selectedUbsName,
  onSelect,
  error,
  manualRa,
  manualUbs,
  onChangeManualRa,
  onChangeManualUbs,
}: CepUbsPickerProps) {
  const [carregando, setCarregando] = useState(false);
  const [erroBusca, setErroBusca] = useState('');
  const [resultado, setResultado] = useState<CepLookupResponseDTO | null>(null);
  const [mostrarInfo, setMostrarInfo] = useState(false);
  const [mostrarManual, setMostrarManual] = useState(false);
  const [raLocal, setRaLocal] = useState(manualRa ?? '');
  const [ubsLocal, setUbsLocal] = useState(manualUbs ?? '');

  const onSelectRef = useRef(onSelect);
  const selectedCnesRef = useRef(selectedCnes);
  const selectedUbsNameRef = useRef(selectedUbsName);

  useEffect(() => {
    onSelectRef.current = onSelect;
    selectedCnesRef.current = selectedCnes;
    selectedUbsNameRef.current = selectedUbsName;
  }, [onSelect, selectedCnes, selectedUbsName]);

  const raAtual = manualRa !== undefined ? manualRa : raLocal;
  const ubsAtual = manualUbs !== undefined ? manualUbs : ubsLocal;

  const digitosCep = limparCep(cep);

  useEffect(() => {
    if (digitosCep.length !== 8 || !cepPertenceAoDf(digitosCep)) {
      return;
    }

    const controller = new AbortController();
    let ativo = true;

    const timer = setTimeout(() => {
      if (!ativo) return;
      setCarregando(true);
      setErroBusca('');

      void lookupCep(digitosCep, undefined, controller.signal)
        .then((res) => {
          if (!ativo) return;
          setResultado(res);
          setCarregando(false);
          setErroBusca('');
          if (res.unidades.length === 0) {
            setMostrarManual(true);
            return;
          }

          const idxAtual = res.unidades.findIndex((u) =>
            unitMatchesSelection(u, selectedCnesRef.current, selectedUbsNameRef.current),
          );
          if (idxAtual >= 0) {
            const selecionadaAtual = res.unidades[idxAtual];
            const criterioAtual: CriterioTerritorial =
              res.criterio === 'referencia_territorial' && idxAtual > 0
                ? 'sugestao_territorial'
                : res.criterio;
            onSelectRef.current({
              cep: formatarCep(digitosCep),
              regiaoAdministrativa: selecionadaAtual.ra_canonica || res.ra_canonica,
              ubsReferencia: selecionadaAtual.nome,
              ubsCnes: selecionadaAtual.cnes,
              ubsEndereco: selecionadaAtual.endereco,
              subarea: selecionadaAtual.subarea ?? res.subarea ?? '',
              criterioTerritorial: criterioAtual,
            });
            return;
          }

          if (
            (res.unidades.length === 1 || res.criterio === 'referencia_territorial') &&
            !selectedCnesRef.current &&
            !selectedUbsNameRef.current
          ) {
            const principal = res.unidades[0];
            onSelectRef.current({
              cep: formatarCep(digitosCep),
              regiaoAdministrativa: principal.ra_canonica || res.ra_canonica,
              ubsReferencia: principal.nome,
              ubsCnes: principal.cnes,
              ubsEndereco: principal.endereco,
              subarea: principal.subarea ?? res.subarea ?? '',
              criterioTerritorial: res.criterio,
            });
          }
        })
        .catch((err) => {
          if (!ativo) return;
          if (err && typeof err === 'object' && 'name' in err && err.name === 'AbortError') {
            return;
          }
          setCarregando(false);
          setResultado(null);
          if (err instanceof ErroApi && (err.status === 404 || err.status === 400)) {
            setErroBusca('CEP não localizado na base territorial do DF. Você pode informar manualmente abaixo.');
          } else {
            setErroBusca('Não foi possível consultar a base de CEP agora. Informe RA e UBS manualmente se preferir.');
          }
          setMostrarManual(true);
        });
    }, 250);

    return () => {
      ativo = false;
      clearTimeout(timer);
      controller.abort();
    };
  }, [digitosCep]);

  function handleCepChange(texto: string) {
    const formatado = maskCep(texto);
    onChangeCep(formatado);
    const digitos = limparCep(formatado);

    if (digitos.length < 8) {
      setCarregando(false);
      setErroBusca('');
      setResultado(null);
      setMostrarManual(false);
      return;
    }

    if (!cepPertenceAoDf(digitos)) {
      setCarregando(false);
      setErroBusca('Informe um CEP válido do Distrito Federal (faixas 70000-000 a 73699-999).');
      setResultado(null);
      setMostrarManual(false);
      return;
    }

    setErroBusca('');
  }

  function escolherUnidade(ubs: UbsSugeridaDTO, idx: number) {
    const criterio: CriterioTerritorial =
      resultado?.criterio === 'referencia_territorial' && idx > 0
        ? 'sugestao_territorial'
        : resultado?.criterio ?? 'sugestao_territorial';
    setMostrarManual(false);
    onSelect({
      cep: formatarCep(cep),
      regiaoAdministrativa: ubs.ra_canonica || resultado?.ra_canonica || '',
      ubsReferencia: ubs.nome,
      ubsCnes: ubs.cnes,
      ubsEndereco: ubs.endereco,
      subarea: ubs.subarea ?? resultado?.subarea ?? '',
      criterioTerritorial: criterio,
    });
  }

  function emitirSelecaoManual(proxRa: string, proxUbs: string) {
    onSelect({
      cep: formatarCep(cep),
      regiaoAdministrativa: proxRa.trim(),
      ubsReferencia: proxUbs.trim(),
      ubsCnes: '',
      ubsEndereco: '',
      subarea: '',
      criterioTerritorial: 'manual',
    });
  }

  function handleManualRaChange(valor: string) {
    if (onChangeManualRa) {
      onChangeManualRa(valor);
    } else {
      setRaLocal(valor);
    }
    emitirSelecaoManual(valor, ubsAtual);
  }

  function handleManualUbsChange(valor: string) {
    if (onChangeManualUbs) {
      onChangeManualUbs(valor);
    } else {
      setUbsLocal(valor);
    }
    emitirSelecaoManual(raAtual, valor);
  }

  const infoCriterio = resultado ? descreverCriterioTerritorial(resultado.criterio, resultado.fonte) : null;
  const badge = resultado ? pillCriterio(resultado.criterio) : null;
  const temCepDf = cepValido(digitosCep) && cepPertenceAoDf(digitosCep);

  return (
    <View className="gap-3">
      <TextField
        label="CEP residencial (DF)"
        icon="location_on"
        value={cep}
        onChangeText={handleCepChange}
        placeholder="70000-000"
        keyboardType="number-pad"
        maxLength={9}
        error={error}
        hint="Consultamos a base da SES-DF para identificar sua Região Administrativa e UBS."
      />

      <View className="flex-row items-center justify-between gap-2">
        <View className="flex-1 flex-row items-center gap-1.5">
          <Icon name="local_hospital" size={16} color="primary" />
          <Txt v="label-md" upper className="text-on-surface-variant">
            Unidade Básica de Saúde (UBS)
          </Txt>
        </View>
        <Pressable
          accessibilityRole="button"
          accessibilityLabel="Orientação sobre UBS de referência"
          hitSlop={8}
          onPress={() => setMostrarInfo((v) => !v)}
          className="flex-row items-center gap-1 rounded-full bg-surface-container px-2.5 py-1 active:opacity-75">
          <Icon name="info" size={15} color="primary" />
          <Txt v="label-sm" className="text-primary">
            {mostrarInfo ? 'Ocultar' : 'Como funciona'}
          </Txt>
        </Pressable>
      </View>

      {mostrarInfo && (
        <View className="rounded-xl border border-primary/20 bg-primary-fixed/40 p-3">
          <Txt v="body-sm" className="text-on-surface">
            {ORIENTACAO_UBS_REFERENCIA}
          </Txt>
        </View>
      )}

      {carregando && (
        <View className="flex-row items-center gap-2.5 rounded-xl bg-surface-container p-3">
          <ActivityIndicator size="small" color={colors.primary} />
          <Txt v="body-sm" className="text-on-surface-variant">
            Consultando CEP {formatarCep(digitosCep)} na base territorial do DF...
          </Txt>
        </View>
      )}

      {!!erroBusca && (
        <View className="flex-row items-start gap-2 rounded-xl border border-tertiary/30 bg-tertiary-fixed/40 p-3">
          <Icon name="warning" size={18} color="tertiary" />
          <Txt v="body-sm" className="flex-1 text-on-surface">
            {erroBusca}
          </Txt>
        </View>
      )}

      {resultado && infoCriterio && badge && (
        <View className="gap-2.5">
          <View className="gap-1.5 rounded-xl bg-surface-container p-3">
            <View className="flex-row flex-wrap items-center justify-between gap-2">
              <Pill label={badge.label} tone={badge.tone} />
              {!!resultado.ra_canonica && (
                <Txt v="label-sm" className="text-primary">
                  RA: {resultado.ra_canonica}
                  {resultado.subarea ? ` • ${resultado.subarea}` : ''}
                </Txt>
              )}
            </View>
            <Txt v="label-lg" className="text-on-surface">
              {infoCriterio.titulo}
            </Txt>
            <Txt v="body-sm" className="text-on-surface-variant">
              {infoCriterio.detalhe}
            </Txt>
          </View>

          {resultado.unidades.map((ubs, idx) => {
            const ativo = unitMatchesSelection(ubs, selectedCnes, selectedUbsName);
            const ehAlternativaRef = resultado.criterio === 'referencia_territorial' && idx > 0;
            return (
              <Pressable
                key={ubs.cnes || ubs.nome}
                accessibilityRole="radio"
                accessibilityState={{ selected: ativo }}
                onPress={() => escolherUnidade(ubs, idx)}
                style={shadow.sm}
                className={`gap-1.5 rounded-xl px-4 py-3 ${
                  ativo
                    ? 'border-2 border-primary bg-primary-fixed/35'
                    : 'border border-outline-variant/40 bg-surface-container-lowest'
                }`}>
                <View className="flex-row items-start justify-between gap-2">
                  <View className="flex-1 flex-row items-start gap-2.5">
                    <View
                      className={`mt-0.5 h-5 w-5 items-center justify-center rounded-full border-2 ${
                        ativo ? 'border-primary' : 'border-outline'
                      }`}>
                      {ativo && <View className="h-2.5 w-2.5 rounded-full bg-primary" />}
                    </View>
                    <View className="flex-1 gap-0.5">
                      <Txt v="label-lg" className="text-on-surface">
                        {ubs.nome}
                      </Txt>
                      {!!ubs.endereco && (
                        <Txt v="body-sm" className="text-on-surface-variant">
                          {ubs.endereco}
                        </Txt>
                      )}
                    </View>
                  </View>
                  <Pill
                    label={ehAlternativaRef ? 'Próxima ao CEP' : badge.label}
                    tone={ehAlternativaRef ? 'neutral' : badge.tone}
                  />
                </View>

                <View className="flex-row flex-wrap items-center gap-2 pl-7">
                  {!!ubs.ra_canonica && (
                    <Txt v="label-sm" className="text-primary">
                      {ubs.ra_canonica}
                    </Txt>
                  )}
                  {!!ubs.cnes && (
                    <Txt v="label-sm" className="text-on-surface-variant">
                      CNES {ubs.cnes}
                    </Txt>
                  )}
                  {!!ubs.subarea && (
                    <Txt v="label-sm" className="text-on-surface-variant">
                      • {ubs.subarea}
                    </Txt>
                  )}
                </View>
              </Pressable>
            );
          })}
        </View>
      )}

      {(temCepDf || mostrarManual) && (
        <Pressable
          accessibilityRole="button"
          onPress={() => setMostrarManual((v) => !v)}
          className="flex-row items-center gap-1.5 self-start py-1 active:opacity-75">
          <Icon name={mostrarManual ? 'expand_less' : 'edit_location_alt'} size={16} color="primary" />
          <Txt v="label-md" className="text-primary">
            {mostrarManual ? 'Ocultar entrada manual' : 'Não encontrei minha UBS / Informar manualmente'}
          </Txt>
        </Pressable>
      )}

      {mostrarManual && (
        <View className="gap-3 rounded-xl border border-outline-variant/50 bg-surface-container-low p-3">
          <Pill label={pillCriterio('manual').label} tone="neutral" />
          <TextField
            label="Região Administrativa (RA)"
            icon="map"
            value={raAtual}
            onChangeText={handleManualRaChange}
            placeholder="Ex.: Ceilândia, Taguatinga, Planaltina"
          />
          <TextField
            label="Unidade Básica de Saúde (UBS)"
            icon="local_hospital"
            value={ubsAtual}
            onChangeText={handleManualUbsChange}
            placeholder="Ex.: UBS 3 de Ceilândia"
          />
        </View>
      )}
    </View>
  );
}
