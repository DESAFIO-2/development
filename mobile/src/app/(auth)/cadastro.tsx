import { router } from 'expo-router';
import { useRef, useState } from 'react';
import { KeyboardAvoidingView, Pressable, ScrollView, Switch, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { Icon } from '@/components/ui/icon';
import { Button, Card } from '@/components/ui/primitives';
import { CepUbsPicker } from '@/components/territorio/cep-ubs-selector';
import { maskCns, maskCpf, maskDate, maskPhone, TextField } from '@/components/ui/text-field';
import { Txt } from '@/components/ui/txt';
import { RESUMO_PRIVACIDADE_CADASTRO, VERSAO_TERMO_LGPD } from '@/legal/termoLgpd';
import { useApp } from '@/state/app-state';
import { cpfValido } from '@/utils/cpf';
import { shadow } from '@/theme/shadows';
import { colors } from '@/theme/tokens';
import { cepPertenceAoDf, cepValido, type CriterioTerritorial, limparCep } from '@/utils/territorio';

const PASSOS = [
  { titulo: 'Seus dados', descricao: 'Vamos começar pelo básico. Use os dados do seu documento.' },
  { titulo: 'Sua saúde', descricao: 'Conecte seu Cartão SUS, CEP e a sua unidade de saúde.' },
  { titulo: 'Segurança', descricao: 'Crie uma senha e escolha como quer ser avisado.' },
];

function PreferenceRow({
  icon,
  titulo,
  texto,
  value,
  onChange,
}: {
  icon: string;
  titulo: string;
  texto: string;
  value: boolean;
  onChange: (v: boolean) => void;
}) {
  return (
    <View className="flex-row items-center justify-between gap-3 rounded-lg bg-surface-container-low p-3">
      <View className="flex-1 flex-row items-center gap-2.5">
        <Icon name={icon} size={20} />
        <View className="flex-1">
          <Txt v="label-lg" className="text-on-surface">
            {titulo}
          </Txt>
          <Txt v="body-sm" className="leading-tight text-on-surface-variant">
            {texto}
          </Txt>
        </View>
      </View>
      <Switch
        value={value}
        onValueChange={onChange}
        accessibilityLabel={titulo}
        trackColor={{ false: colors['surface-container-highest'], true: colors.primary }}
        thumbColor={colors['surface-container-lowest']}
      />
    </View>
  );
}

export default function Cadastro() {
  const insets = useSafeAreaInsets();
  const { cadastrar } = useApp();
  const [passo, setPasso] = useState(0);
  const [carregando, setCarregando] = useState(false);
  const scrollRef = useRef<React.ComponentRef<typeof ScrollView>>(null);
  const [form, setForm] = useState({
    nomeCompleto: '',
    cpf: '',
    nascimento: '',
    celular: '',
    cns: '',
    email: '',
    cep: '',
    regiaoAdministrativa: '',
    subarea: '',
    ubs: '',
    ubsCnes: '',
    ubsEndereco: '',
    criterioTerritorial: '' as CriterioTerritorial,
    senha: '',
    confirmar: '',
  });
  const [prefs, setPrefs] = useState({ lembretesAtivos: true, consentimentoIa: false, termos: false });
  const [erros, setErros] = useState<Record<string, string>>({});

  const set = (campo: keyof typeof form) => (valor: string) => setForm((f) => ({ ...f, [campo]: valor }));

  function validar() {
    const e: Record<string, string> = {};
    if (passo === 0) {
      if (form.nomeCompleto.trim().split(' ').length < 2) e.nomeCompleto = 'Digite nome e sobrenome.';
      if (form.cpf.replace(/\D/g, '').length !== 11) e.cpf = 'CPF precisa ter 11 números.';
      else if (!cpfValido(form.cpf)) e.cpf = 'Confira o CPF: os números não conferem.';
      if (form.nascimento.length !== 10) e.nascimento = 'Use o formato DD/MM/AAAA.';
      if (form.celular.replace(/\D/g, '').length < 10) e.celular = 'Digite o celular com DDD.';
    }
    if (passo === 1) {
      const cns = form.cns.replace(/\D/g, '');
      if (cns.length > 0 && cns.length !== 15) e.cns = 'O Cartão SUS tem 15 números.';
      const cepDigitos = limparCep(form.cep);
      if (!cepValido(cepDigitos)) {
        e.cep = 'Informe seu CEP completo (8 dígitos).';
      } else if (!cepPertenceAoDf(cepDigitos)) {
        e.cep = 'Informe um CEP válido do Distrito Federal.';
      }
      if (!form.ubs.trim()) {
        e.ubs = 'Selecione ou informe sua unidade de saúde (UBS).';
      }
    }
    if (passo === 2) {
      if (form.senha.length < 8) e.senha = 'Use pelo menos 8 caracteres.';
      if (form.confirmar !== form.senha) e.confirmar = 'As senhas não são iguais.';
      if (!prefs.termos) e.termos = 'Você precisa aceitar os termos para continuar.';
    }
    setErros(e);
    return Object.keys(e).length === 0;
  }

  async function avancar() {
    if (carregando || !validar()) return;
    if (passo < 2) {
      setPasso(passo + 1);
      scrollRef.current?.scrollTo({ y: 0, animated: true });
      return;
    }
    setCarregando(true);
    const r = await cadastrar(
      {
        nomeCompleto: form.nomeCompleto,
        cpf: form.cpf,
        nascimento: form.nascimento,
        celular: form.celular,
        email: form.email,
        cep: form.cep,
        regiaoAdministrativa: form.regiaoAdministrativa,
        ubsReferencia: form.ubs,
        ubsCnes: form.ubsCnes,
        ubsEndereco: form.ubsEndereco,
        subarea: form.subarea,
        criterioTerritorial: form.criterioTerritorial,
        ubs: form.ubs,
        cidade: form.regiaoAdministrativa ? `${form.regiaoAdministrativa}, DF` : 'Brasília, DF',
        ...(form.cns ? { cns: form.cns } : {}),
        consentimento: {
          versaoTermo: VERSAO_TERMO_LGPD,
          aceitoEmUtc: new Date().toISOString(),
          escopoIaExterna: prefs.consentimentoIa,
          revogadoEmUtc: null,
        },
      },
      form.senha,
      { lembretesAtivos: prefs.lembretesAtivos },
    );
    setCarregando(false);
    if (r.ok) {
      router.replace('/inicio');
      return;
    }
    // Erro de CPF volta ao primeiro passo; o resto (senha fraca, conta existente) fica aqui.
    if (/cpf/i.test(r.erro)) {
      setPasso(0);
      setErros({ cpf: r.erro });
    } else {
      setErros({ senha: r.erro });
    }
  }

  function voltar() {
    if (passo > 0) {
      setPasso(passo - 1);
      scrollRef.current?.scrollTo({ y: 0, animated: true });
    } else router.back();
  }

  return (
    <KeyboardAvoidingView className="flex-1 bg-canvas" behavior="padding">
      {/* Cabeçalho com progresso */}
      <View className="gap-4 bg-surface-container-lowest px-4 pb-4" style={[{ paddingTop: insets.top + 12 }, shadow.header]}>
        <View className="flex-row items-center gap-3">
          <Pressable
            accessibilityRole="button"
            accessibilityLabel="Voltar"
            onPress={voltar}
            className="h-11 w-11 items-center justify-center rounded-full bg-surface-container active:opacity-70">
            <Icon name="arrow_back" size={22} />
          </Pressable>
          <View className="flex-1">
            <Txt v="label-sm" upper className="text-on-surface-variant">
              Criar conta • Passo {passo + 1} de 3
            </Txt>
            <Txt v="headline-sm" w="medium" className="text-primary">
              {PASSOS[passo].titulo}
            </Txt>
          </View>
        </View>
        <View className="flex-row gap-1.5">
          {PASSOS.map((p, i) => (
            <View
              key={p.titulo}
              className={`h-1.5 flex-1 rounded-full ${i <= passo ? 'bg-secondary' : 'bg-surface-container-highest'}`}
            />
          ))}
        </View>
      </View>

      <ScrollView
        ref={scrollRef}
        keyboardShouldPersistTaps="handled"
        contentContainerClassName="gap-4 px-4 pt-5"
        contentContainerStyle={{ paddingBottom: insets.bottom + 24 }}>
        <Txt v="body-md" className="text-on-surface-variant">
          {PASSOS[passo].descricao}
        </Txt>

        {passo === 0 && (
          <>
            <TextField
              label="Nome completo"
              icon="person"
              placeholder="Como está no seu documento"
              autoCapitalize="words"
              value={form.nomeCompleto}
              onChangeText={set('nomeCompleto')}
              error={erros.nomeCompleto}
            />
            <TextField
              label="CPF"
              icon="badge"
              placeholder="000.000.000-00"
              keyboardType="number-pad"
              value={form.cpf}
              onChangeText={(t) => set('cpf')(maskCpf(t))}
              error={erros.cpf}
            />
            <TextField
              label="Data de nascimento"
              icon="cake"
              placeholder="DD/MM/AAAA"
              keyboardType="number-pad"
              value={form.nascimento}
              onChangeText={(t) => set('nascimento')(maskDate(t))}
              error={erros.nascimento}
            />
            <TextField
              label="Celular"
              icon="smartphone"
              placeholder="(61) 90000-0000"
              keyboardType="phone-pad"
              value={form.celular}
              onChangeText={(t) => set('celular')(maskPhone(t))}
              error={erros.celular}
              hint="Usamos para enviar lembretes e o código de acesso."
            />
          </>
        )}

        {passo === 1 && (
          <>
            <TextField
              label="Cartão Nacional de Saúde (opcional)"
              icon="credit_card"
              placeholder="000 0000 0000 0000"
              keyboardType="number-pad"
              value={form.cns}
              onChangeText={(t) => set('cns')(maskCns(t))}
              error={erros.cns}
              hint="Não sabe o número? Encontramos pelo seu CPF depois."
            />
            <TextField
              label="E-mail (opcional)"
              icon="mail"
              placeholder="seuemail@exemplo.com"
              keyboardType="email-address"
              autoCapitalize="none"
              value={form.email}
              onChangeText={set('email')}
            />
            <CepUbsPicker
              cep={form.cep}
              onChangeCep={(cepFormatado) => {
                setErros((x) => ({ ...x, cep: '', ubs: '' }));
                setForm((f) => {
                  if (limparCep(cepFormatado) === limparCep(f.cep)) {
                    return { ...f, cep: cepFormatado };
                  }
                  return {
                    ...f,
                    cep: cepFormatado,
                    regiaoAdministrativa: '',
                    subarea: '',
                    ubs: '',
                    ubsCnes: '',
                    ubsEndereco: '',
                    criterioTerritorial: '',
                  };
                });
              }}
              selectedCnes={form.ubsCnes}
              selectedUbsName={form.ubs}
              onSelect={(sel) => {
                setErros((x) => ({ ...x, cep: '', ubs: '' }));
                setForm((f) => ({
                  ...f,
                  cep: sel.cep || f.cep,
                  regiaoAdministrativa: sel.regiaoAdministrativa,
                  subarea: sel.subarea,
                  ubs: sel.ubsReferencia,
                  ubsCnes: sel.ubsCnes,
                  ubsEndereco: sel.ubsEndereco,
                  criterioTerritorial: sel.criterioTerritorial,
                }));
              }}
              manualRa={form.regiaoAdministrativa}
              manualUbs={form.ubs}
              onChangeManualRa={(ra) => {
                setErros((x) => ({ ...x, ubs: '' }));
                setForm((f) => ({
                  ...f,
                  regiaoAdministrativa: ra,
                  criterioTerritorial: 'manual',
                }));
              }}
              onChangeManualUbs={(ubs) => {
                setErros((x) => ({ ...x, ubs: '' }));
                setForm((f) => ({
                  ...f,
                  ubs,
                  ubsCnes: '',
                  ubsEndereco: '',
                  subarea: '',
                  criterioTerritorial: 'manual',
                }));
              }}
              error={erros.cep}
            />
            {!!erros.ubs && (
              <Txt v="label-sm" className="text-error">
                {erros.ubs}
              </Txt>
            )}
          </>
        )}

        {passo === 2 && (
          <>
            <TextField
              label="Crie uma senha"
              icon="lock"
              placeholder="Mínimo de 8 caracteres"
              password
              value={form.senha}
              onChangeText={set('senha')}
              error={erros.senha}
            />
            <TextField
              label="Confirme a senha"
              icon="lock"
              placeholder="Digite a senha de novo"
              password
              value={form.confirmar}
              onChangeText={set('confirmar')}
              error={erros.confirmar}
            />
            <Card className="gap-2.5">
              <Txt v="title-md" className="text-primary">
                Como quer ser avisado?
              </Txt>
              <PreferenceRow
                icon="notifications_active"
                titulo="Lembretes de medicamentos"
                texto="Envia notificações locais nos horários das doses e nos adiamentos; relógios pareados podem espelhá-las."
                value={prefs.lembretesAtivos}
                onChange={(v) => setPrefs((p) => ({ ...p, lembretesAtivos: v }))}
              />
              <PreferenceRow
                icon="auto_awesome"
                titulo="Autorizar IA externa opcional"
                texto="Quando ligada na API, textos mascarados podem usar provedor externo (LGPD Art. 33)."
                value={prefs.consentimentoIa}
                onChange={(v) => setPrefs((p) => ({ ...p, consentimentoIa: v }))}
              />
            </Card>
            <View className="gap-2.5 rounded-xl bg-surface-container p-3.5">
              <Pressable
                accessibilityRole="checkbox"
                accessibilityState={{ checked: prefs.termos }}
                onPress={() => setPrefs((p) => ({ ...p, termos: !p.termos }))}
                className="flex-row items-start gap-3 active:opacity-80">
                <Icon
                  name={prefs.termos ? 'check_box' : 'check_box_outline_blank'}
                  size={22}
                  color={erros.termos && !prefs.termos ? 'error' : 'primary'}
                />
                <Txt v="body-sm" className="flex-1 text-on-surface">
                  {RESUMO_PRIVACIDADE_CADASTRO}
                </Txt>
              </Pressable>
              <Pressable
                accessibilityRole="link"
                onPress={() => router.push('/termos-lgpd')}
                className="ml-8 flex-row items-center gap-1.5 self-start py-0.5 active:opacity-70">
                <Icon name="description" size={16} color="primary" />
                <Txt v="label-md" className="text-primary underline">
                  Ler Termos de Uso e Política de Privacidade ({VERSAO_TERMO_LGPD})
                </Txt>
              </Pressable>
            </View>
            {erros.termos && (
              <Txt v="body-sm" className="-mt-2 text-error">
                {erros.termos}
              </Txt>
            )}
          </>
        )}

        <Button
          label={passo < 2 ? 'Continuar' : carregando ? 'Criando conta...' : 'Criar minha conta'}
          disabled={carregando}
          iconRight={passo < 2 ? 'arrow_forward' : undefined}
          icon={passo === 2 ? 'how_to_reg' : undefined}
          iconColor="tertiary-fixed"
          size="lg"
          className="mt-2"
          onPress={avancar}
        />
        {passo === 0 && (
          <Pressable accessibilityRole="link" className="items-center py-2" onPress={() => router.back()}>
            <Txt v="label-lg" className="text-on-surface-variant">
              Já tenho conta. <Txt v="label-lg" className="text-primary underline">Entrar</Txt>
            </Txt>
          </Pressable>
        )}
      </ScrollView>
    </KeyboardAvoidingView>
  );
}
