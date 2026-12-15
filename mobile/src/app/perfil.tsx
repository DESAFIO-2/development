import { router } from 'expo-router';
import { useState } from 'react';
import { Alert, Pressable, ScrollView, Switch, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { BackHeader } from '@/components/layout/app-header';
import { CepUbsPicker } from '@/components/territorio/cep-ubs-selector';
import { Icon } from '@/components/ui/icon';
import { Button, Card, LinearGradient } from '@/components/ui/primitives';
import { Txt } from '@/components/ui/txt';
import { RESUMO_PRIVACIDADE_PERFIL, VERSAO_TERMO_LGPD } from '@/legal/termoLgpd';
import { useApp } from '@/state/app-state';
import { shadow } from '@/theme/shadows';
import { gradients } from '@/theme/gradients';
import { colors } from '@/theme/tokens';
import {
  cepPertenceAoDf,
  cepValido,
  type CriterioTerritorial,
  descreverCriterioTerritorial,
  extrairContextoTerritorial,
  limparCep,
} from '@/utils/territorio';

function Linha({ icon, label, valor }: { icon: string; label: string; valor?: string }) {
  return (
    <View className="flex-row items-center gap-3 py-2.5">
      <Icon name={icon} size={20} color="on-surface-variant" />
      <View className="flex-1">
        <Txt v="label-sm" w="medium" className="text-on-surface-variant">
          {label}
        </Txt>
        <Txt v="body-md" className="text-primary">
          {valor || '—'}
        </Txt>
      </View>
    </View>
  );
}

function Preferencia({
  icon,
  label,
  value,
  onChange,
  disabled = false,
}: {
  icon: string;
  label: string;
  value: boolean;
  onChange: (v: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <View className={`flex-row items-center gap-3 py-2 ${disabled ? 'opacity-50' : ''}`}>
      <Icon name={icon} size={20} />
      <Txt v="label-lg" className="flex-1 text-on-surface">
        {label}
      </Txt>
      <Switch
        value={value}
        onValueChange={onChange}
        disabled={disabled}
        accessibilityLabel={label}
        accessibilityState={{ disabled }}
        trackColor={{ false: colors['surface-container-highest'], true: colors.primary }}
        thumbColor={colors['surface-container-lowest']}
      />
    </View>
  );
}

export default function Perfil() {
  const insets = useSafeAreaInsets();
  const {
    usuario,
    lembretesAtivos,
    definirLembretesAtivos,
    sair,
    apagarMeusDados,
    atualizarConsentimentoConta,
    atualizarTerritorio,
    toast,
  } = useApp();
  const [salvandoConsent, setSalvandoConsent] = useState(false);
  const territorio = extrairContextoTerritorial(usuario);
  const infoCriterio = territorio.criterio_territorial
    ? descreverCriterioTerritorial(territorio.criterio_territorial)
    : null;
  const [editandoTerritorio, setEditandoTerritorio] = useState(false);
  const [salvandoTerritorio, setSalvandoTerritorio] = useState(false);
  const [erroTerritorio, setErroTerritorio] = useState('');
  const [cepDraft, setCepDraft] = useState(territorio.cep);
  const [raDraft, setRaDraft] = useState(territorio.regiao_administrativa);
  const [ubsDraft, setUbsDraft] = useState(territorio.ubs_referencia || usuario?.ubs || '');
  const [cnesDraft, setCnesDraft] = useState(territorio.ubs_cnes);
  const [endDraft, setEndDraft] = useState(usuario?.ubsEndereco ?? '');
  const [subareaDraft, setSubareaDraft] = useState(usuario?.subarea ?? '');
  const [criterioDraft, setCriterioDraft] = useState<CriterioTerritorial>(territorio.criterio_territorial);

  const consent = usuario?.consentimento;
  const consentVigente = Boolean(consent && !consent.revogadoEmUtc && consent.aceitoEmUtc);
  // Aceite de uma versão anterior do termo não vale: a pessoa precisa aceitar a atual.
  const termoDesatualizado = consentVigente && consent?.versaoTermo !== VERSAO_TERMO_LGPD;
  const consentAtivo = consentVigente && !termoDesatualizado;

  function confirmarRevogar() {
    Alert.alert(
      'Revogar consentimento LGPD?',
      'A conta registrará a revogação na API para interromper novos envios à IA externa. Seus dados locais permanecem cifrados até você apagá-los.',
      [
        { text: 'Cancelar', style: 'cancel' },
        {
          text: 'Revogar',
          style: 'destructive',
          onPress: async () => {
            setSalvandoConsent(true);
            const res = await atualizarConsentimentoConta({ aceito: false, escopoIaExterna: false });
            setSalvandoConsent(false);
            toast(res.ok ? 'Consentimento revogado.' : res.erro, res.ok ? 'verified_user' : 'error');
          },
        },
      ],
    );
  }

  async function salvarConsentimento(escopoIa: boolean) {
    if (salvandoConsent) return;
    setSalvandoConsent(true);
    const res = await atualizarConsentimentoConta({ aceito: true, escopoIaExterna: escopoIa });
    setSalvandoConsent(false);
    toast(res.ok ? 'Consentimento atualizado.' : res.erro, res.ok ? 'verified_user' : 'error');
  }

  /** Só muda o escopo de IA de um consentimento que já está ativo na versão atual. */
  function alterarEscopoIa(v: boolean) {
    if (!consentAtivo) return;
    salvarConsentimento(v);
  }

  /** Aceite (ou reaceite) do termo: sempre explícito, nunca por efeito colateral de outro botão. */
  function confirmarAceite() {
    Alert.alert(
      'Aceitar o termo LGPD?',
      `Você confirma o aceite dos Termos de Uso e Política de Privacidade (versão ${VERSAO_TERMO_LGPD}). A IA externa continua desligada; você pode ligá-la depois.`,
      [
        { text: 'Cancelar', style: 'cancel' },
        { text: 'Ler termo', onPress: () => router.push('/termos-lgpd') },
        { text: 'Aceitar', onPress: () => salvarConsentimento(false) },
      ],
    );
  }

  function abrirEditorTerritorio() {
    setCepDraft(territorio.cep);
    setRaDraft(territorio.regiao_administrativa);
    setUbsDraft(territorio.ubs_referencia || usuario?.ubs || '');
    setCnesDraft(territorio.ubs_cnes);
    setEndDraft(usuario?.ubsEndereco ?? '');
    setSubareaDraft(usuario?.subarea ?? '');
    setCriterioDraft(territorio.criterio_territorial);
    setErroTerritorio('');
    setEditandoTerritorio(true);
  }

  async function salvarTerritorio() {
    const digitos = limparCep(cepDraft);
    if (!cepValido(digitos) || !cepPertenceAoDf(digitos)) {
      setErroTerritorio('Informe um CEP válido do Distrito Federal.');
      return;
    }
    if (!ubsDraft.trim()) {
      setErroTerritorio('Selecione ou informe sua UBS de referência.');
      return;
    }
    setSalvandoTerritorio(true);
    setErroTerritorio('');
    const r = await atualizarTerritorio({
      cep: cepDraft,
      regiaoAdministrativa: raDraft,
      ubsReferencia: ubsDraft,
      ubsCnes: cnesDraft,
      ubsEndereco: endDraft,
      subarea: subareaDraft,
      criterioTerritorial: criterioDraft,
    });
    setSalvandoTerritorio(false);
    if (!r.ok) {
      setErroTerritorio(r.erro || 'Não foi possível atualizar seu CEP e UBS.');
      return;
    }
    setEditandoTerritorio(false);
    toast('CEP e UBS atualizados.');
  }

  function confirmarApagar() {
    Alert.alert(
      'Apagar seus dados deste aparelho?',
      'Remédios, receitas, consultas e alarmes cadastrados aqui serão apagados. Isso não pode ser desfeito.',
      [
        { text: 'Cancelar', style: 'cancel' },
        { text: 'Apagar', style: 'destructive', onPress: () => apagarMeusDados() },
      ],
    );
  }
  return (
    <View className="flex-1 bg-canvas">
      <BackHeader title="Meu Perfil" />
      <ScrollView contentContainerClassName="gap-4 px-4 pt-4" contentContainerStyle={{ paddingBottom: insets.bottom + 24 }}>
        <LinearGradient
          colors={gradients.brandHero}
          start={{ x: 0, y: 0 }}
          end={{ x: 1, y: 1 }}
          className="flex-row items-center gap-4 overflow-hidden rounded-2xl p-5"
          style={shadow.xl}>
          <View className="h-16 w-16 items-center justify-center rounded-full bg-primary-fixed">
            <Txt v="headline-md" className="text-primary">
              {usuario?.nome?.charAt(0) || '?'}
            </Txt>
          </View>
          <View className="flex-1">
            <Txt v="title-lg" className="text-on-primary">
              {usuario?.nomeCompleto}
            </Txt>
            <Txt v="body-sm" className="text-primary-fixed">
              {usuario?.cns ? `CNS ${usuario.cns}` : 'Cartão SUS não informado'}
            </Txt>
            <View className="mt-1 flex-row items-center gap-1">
              <Icon name="location_on" size={14} color="secondary-fixed" />
              <Txt v="label-sm" className="text-surface-bright">
                {[territorio.ubs_referencia || usuario?.ubs, territorio.regiao_administrativa]
                  .filter(Boolean)
                  .join(' • ')}
              </Txt>
            </View>
          </View>
        </LinearGradient>

        <Card className="px-4 py-2">
          <Linha icon="badge" label="CPF" valor={usuario?.cpf} />
          <Linha icon="cake" label="Data de nascimento" valor={usuario?.nascimento} />
          <Linha icon="smartphone" label="Celular" valor={usuario?.celular} />
          <Linha icon="mail" label="E-mail" valor={usuario?.email} />
        </Card>

        <Card className="gap-3 px-4 py-3">
          <View className="flex-row flex-wrap items-center justify-between gap-2">
            <Txt v="label-md" upper className="flex-1 text-on-surface-variant">
              Território e UBS de referência
            </Txt>
            {!editandoTerritorio && (
              <Button
                label="Atualizar CEP"
                icon="edit_location_alt"
                variant="surface"
                size="sm"
                onPress={abrirEditorTerritorio}
              />
            )}
          </View>

          <Linha icon="pin_drop" label="CEP" valor={territorio.cep || 'Não informado'} />
          <Linha icon="map" label="Região Administrativa" valor={territorio.regiao_administrativa || 'Não informada'} />
          <Linha
            icon="local_hospital"
            label="UBS de referência"
            valor={
              territorio.ubs_cnes
                ? `${territorio.ubs_referencia || usuario?.ubs || 'Não informada'} (CNES ${territorio.ubs_cnes})`
                : territorio.ubs_referencia || usuario?.ubs || 'Não informada'
            }
          />
          {infoCriterio && <Linha icon="verified" label="Critério territorial" valor={infoCriterio.titulo} />}

          {editandoTerritorio && (
            <View className="mt-1 gap-3 border-t border-surface-container pt-3">
              <CepUbsPicker
                cep={cepDraft}
                onChangeCep={(novoCep) => {
                  setErroTerritorio('');
                  if (limparCep(novoCep) === limparCep(cepDraft)) {
                    setCepDraft(novoCep);
                    return;
                  }
                  setCepDraft(novoCep);
                  setRaDraft('');
                  setUbsDraft('');
                  setCnesDraft('');
                  setEndDraft('');
                  setSubareaDraft('');
                  setCriterioDraft('');
                }}
                selectedCnes={cnesDraft}
                selectedUbsName={ubsDraft}
                onSelect={(sel) => {
                  setErroTerritorio('');
                  setCepDraft(sel.cep || cepDraft);
                  setRaDraft(sel.regiaoAdministrativa);
                  setUbsDraft(sel.ubsReferencia);
                  setCnesDraft(sel.ubsCnes);
                  setEndDraft(sel.ubsEndereco);
                  setSubareaDraft(sel.subarea);
                  setCriterioDraft(sel.criterioTerritorial);
                }}
                manualRa={raDraft}
                manualUbs={ubsDraft}
                onChangeManualRa={setRaDraft}
                onChangeManualUbs={setUbsDraft}
                error={erroTerritorio}
              />
              <View className="flex-row gap-2">
                <Button
                  label="Cancelar"
                  variant="surface"
                  size="sm"
                  className="flex-1"
                  disabled={salvandoTerritorio}
                  onPress={() => {
                    setEditandoTerritorio(false);
                    setErroTerritorio('');
                  }}
                />
                <Button
                  label={salvandoTerritorio ? 'Salvando...' : 'Salvar território'}
                  variant="primary"
                  size="sm"
                  className="flex-1"
                  disabled={salvandoTerritorio}
                  onPress={salvarTerritorio}
                />
              </View>
            </View>
          )}
        </Card>

        <Card className="px-4 py-2">
          <Txt v="label-md" upper className="pt-2 text-on-surface-variant">
            Preferências
          </Txt>
          <Preferencia
            icon="notifications_active"
            label="Lembretes de medicamentos"
            value={lembretesAtivos}
            onChange={definirLembretesAtivos}
          />
          <Txt v="body-sm" className="pb-2 text-on-surface-variant">
            Controla notificações diárias e adiamentos desta conta neste aparelho. O tamanho das letras segue a
            configuração de acessibilidade do celular.
          </Txt>
        </Card>

        <Pressable
          onPress={() => router.push('/alerta-pulseira')}
          className="flex-row items-center gap-3 rounded-xl bg-surface-container p-4 active:opacity-80">
          <Icon name="watch" size={22} />
          <View className="flex-1">
            <Txt v="label-lg" className="text-primary">
              Configurar pulseira ou relógio
            </Txt>
            <Txt v="body-sm" className="text-on-surface-variant">
              Espelha as notificações quando os lembretes estão ativos no sistema
            </Txt>
          </View>
          <Icon name="chevron_right" size={22} color="on-surface-variant" />
        </Pressable>

        <Card className="gap-2 px-4 py-3">
          <Txt v="label-md" upper className="text-on-surface-variant">
            Privacidade e consentimento LGPD (A05)
          </Txt>
          <Txt v="body-sm" className="text-on-surface">
            {consentAtivo
              ? `Aceito na versão ${consent?.versaoTermo ?? VERSAO_TERMO_LGPD}${consent?.aceitoEmUtc ? ` (${consent.aceitoEmUtc.slice(0, 10)})` : ''}.`
              : termoDesatualizado
                ? `O termo mudou: você aceitou a versão ${consent?.versaoTermo}. Aceite a versão ${VERSAO_TERMO_LGPD} para continuar.`
                : consent?.revogadoEmUtc
                ? `Revogado em ${consent.revogadoEmUtc.slice(0, 10)} (versão ${consent.versaoTermo}).`
                : 'Sem registro de consentimento salvo para esta conta.'}
          </Txt>
          <Preferencia
            icon="auto_awesome"
            label="Autorizar IA externa opcional"
            value={Boolean(consentAtivo && consent?.escopoIaExterna)}
            onChange={alterarEscopoIa}
            disabled={!consentAtivo || salvandoConsent}
          />
          <Pressable
            accessibilityRole="link"
            onPress={() => router.push('/termos-lgpd')}
            className="flex-row items-center gap-1.5 self-start py-1 active:opacity-70">
            <Icon name="description" size={16} color="primary" />
            <Txt v="label-md" className="text-primary underline">
              Ler termo completo ({VERSAO_TERMO_LGPD})
            </Txt>
          </Pressable>
          {consentAtivo ? (
            <Pressable
              accessibilityRole="button"
              disabled={salvandoConsent}
              onPress={confirmarRevogar}
              className="items-start py-1">
              <Txt v="label-md" className="text-error underline">
                Revogar consentimento LGPD
              </Txt>
            </Pressable>
          ) : (
            <Pressable
              accessibilityRole="button"
              disabled={salvandoConsent}
              onPress={confirmarAceite}
              className="items-start py-1">
              <Txt v="label-md" className="text-primary underline">
                Registrar aceite LGPD ({VERSAO_TERMO_LGPD})
              </Txt>
            </Pressable>
          )}
        </Card>

        <Button label="Sair da conta" icon="logout" variant="white" iconColor="error" style={shadow.sm} onPress={sair} />
        <Pressable accessibilityRole="button" onPress={confirmarApagar} className="items-center py-2">
          <Txt v="label-lg" className="text-error underline">
            Apagar meus dados deste aparelho
          </Txt>
        </Pressable>
        <Txt v="body-sm" className="text-center text-on-surface-variant">
          {RESUMO_PRIVACIDADE_PERFIL}
        </Txt>
        <Txt v="label-sm" w="medium" className="text-center text-on-surface-variant">
          RemedIA • versão 1.0.0
        </Txt>
      </ScrollView>
    </View>
  );
}
