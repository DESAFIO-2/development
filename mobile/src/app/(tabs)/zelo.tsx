import { router } from 'expo-router';
import { useRef, useState } from 'react';
import {
  ActivityIndicator,
  KeyboardAvoidingView,
  Linking,
  Platform,
  Pressable,
  ScrollView,
  TextInput,
  View,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { GuidanceBlocksList } from '@/components/chat/guidance-blocks';
import { AppHeader } from '@/components/layout/app-header';
import { Icon } from '@/components/ui/icon';
import { Button, IconButton, LinearGradient, Pill, PulseDot } from '@/components/ui/primitives';
import { Txt } from '@/components/ui/txt';
import { type AgentResponse, ErroApi, type GuidanceBlockDTO, orchestrateAgents } from '@/services/api';
import { useApp } from '@/state/app-state';
import { gradients } from '@/theme/gradients';
import { shadow } from '@/theme/shadows';
import { colors } from '@/theme/tokens';
import { canaisApoioParaResposta, type TelefoneApoio } from '@/utils/blocos';
import { horaAgora } from '@/utils/datas';
import { extrairFontes, type FonteNormalizada } from '@/utils/fontes';
import { extrairContextoTerritorial } from '@/utils/territorio';

const SUGESTOES = [
  { icon: 'local_pharmacy', texto: 'Onde retiro remédio de graça?' },
  { icon: 'event_available', texto: 'Quanto tempo vale uma receita?' },
  { icon: 'badge', texto: 'O que levar para retirar na farmácia?' },
  { icon: 'favorite', texto: 'Remédio para pressão é gratuito?' },
];

type Msg =
  | { id: string; de: 'eu'; texto: string; hora: string }
  | {
      id: string;
      de: 'remedia';
      texto: string;
      hora: string;
      aviso?: string;
      alerta?: boolean;
      deterministica?: boolean;
      fontes?: FonteNormalizada[];
      blocos?: GuidanceBlockDTO[];
      apoios?: TelefoneApoio[];
    };

/** Texto que o cidadão lê, a partir da resposta da API. */
function textoDaResposta(r: AgentResponse): string {
  return (r.resposta_adicional ?? '').trim() || r.card.resumo_acolhedor;
}

function mensagemDeErro(e: unknown): string {
  if (e instanceof ErroApi && e.status === 429) return 'Recebi muitas perguntas seguidas. Espere um minuto e pergunte de novo.';
  return 'Não consegui responder agora. Confira a internet e tente de novo. Se for urgente, ligue 136 ou 192.';
}

function AvatarRemedIA({ icon = 'graphic_eq' }: { icon?: string }) {
  return (
    <LinearGradient
      colors={gradients.brandCard}
      start={{ x: 0, y: 0 }}
      end={{ x: 1, y: 1 }}
      className="mt-0.5 h-8 w-8 items-center justify-center rounded-full"
      style={shadow.sm}>
      <Icon name={icon} size={16} color="on-primary" />
    </LinearGradient>
  );
}

function FontesConsultadas({ fontes }: { fontes: FonteNormalizada[] }) {
  const [aberta, setAberta] = useState(false);

  return (
    <View className="mt-3 border-t border-outline-variant/40 pt-2.5">
      <Pressable
        accessibilityRole="button"
        accessibilityState={{ expanded: aberta }}
        onPress={() => setAberta((v) => !v)}
        className="flex-row items-center justify-between gap-2 rounded-lg bg-surface-container-low px-2.5 py-2 active:opacity-80">
        <View className="flex-1 flex-row items-center gap-1.5">
          <Icon name="menu_book" size={16} color="primary" />
          <Txt v="label-sm" className="text-primary">
            Fontes oficiais consultadas ({fontes.length})
          </Txt>
        </View>
        <Icon name={aberta ? 'expand_less' : 'expand_more'} size={18} color="on-surface-variant" />
      </Pressable>
      {aberta && (
        <View className="mt-2 gap-2">
          {fontes.map((f) => (
            <View key={f.id} className="rounded-lg bg-surface-container-low px-3 py-2">
              <Txt v="label-sm" className="text-primary">
                {f.titulo}
                {f.pagina ? ` • p. ${f.pagina}` : ''}
              </Txt>
              {f.secao ? (
                <Txt v="label-sm" w="medium" className="mt-0.5 text-on-surface-variant">
                  Seção: {f.secao}
                </Txt>
              ) : null}
              {f.trecho ? (
                <Txt v="body-sm" className="mt-1 text-on-surface-variant" numberOfLines={4}>
                  {f.trecho}
                </Txt>
              ) : null}
            </View>
          ))}
          <Txt v="label-sm" w="medium" className="text-on-surface-variant">
            Trechos oficiais consultados; não substituem avaliação clínica na UBS.
          </Txt>
        </View>
      )}
    </View>
  );
}

function BolhaRemedIA({
  children,
  hora,
  rodape = 'RemedIA',
}: {
  children: React.ReactNode;
  hora: string;
  rodape?: string;
}) {
  return (
    <View className="max-w-[94%] flex-row items-start gap-2.5">
      <AvatarRemedIA />
      <View className="flex-1 overflow-hidden rounded-2xl rounded-tl-sm bg-surface-container-lowest p-4" style={shadow.sm}>
        {children}
        <Txt v="label-sm" w="medium" className="mt-2 text-right text-on-surface-variant">
          {hora} • {rodape}
        </Txt>
      </View>
    </View>
  );
}

function BolhaEu({ texto, hora }: { texto: string; hora: string }) {
  return (
    <View className="ml-auto max-w-[88%] flex-row items-end gap-2">
      <View className="shrink rounded-2xl rounded-br-sm bg-primary p-3.5" style={shadow.sm}>
        <Txt v="body-md" className="text-on-primary">
          {texto}
        </Txt>
        <Txt v="label-sm" w="medium" className="mt-1 text-right text-primary-fixed-dim">
          {hora} • Enviado
        </Txt>
      </View>
      <View className="h-8 w-8 items-center justify-center rounded-full bg-primary-fixed" style={shadow.sm}>
        <Icon name="person" size={18} color="on-primary-fixed" />
      </View>
    </View>
  );
}

export default function RemedIAScreen() {
  const insets = useSafeAreaInsets();
  const { usuario, toast } = useApp();
  const territorio = extrairContextoTerritorial(usuario);
  const [horaSaudacao] = useState(() => horaAgora());
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [texto, setTexto] = useState('');
  const [pensando, setPensando] = useState(false);
  const scroll = useRef<React.ComponentRef<typeof ScrollView>>(null);

  const espacoTabBar = 64 + Math.max(insets.bottom, 12) + 8;
  const rolar = () => setTimeout(() => scroll.current?.scrollToEnd({ animated: true }), 50);

  const resumoTerritorio = [
    territorio.regiao_administrativa,
    territorio.ubs_referencia,
    territorio.cep ? `CEP ${territorio.cep}` : '',
  ]
    .filter(Boolean)
    .join(' • ');

  async function enviar(t = texto) {
    const pergunta = t.trim();
    if (!pergunta || pensando) return;
    setTexto('');
    setMsgs((m) => [...m, { id: `u${Date.now()}`, de: 'eu', texto: pergunta, hora: horaAgora() }]);
    setPensando(true);
    rolar();
    try {
      const regiao = territorio.regiao_administrativa;
      const r = await orchestrateAgents({
        pergunta_adicional: pergunta,
        ...(regiao ? { regiao_administrativa: regiao } : {}),
      });
      const fontes = extrairFontes(r);
      const apoios = canaisApoioParaResposta(r);
      const deterministica =
        r.primary_route !== 'BLOQUEADO' &&
        (r.generation?.status === 'DETERMINISTICO' || Boolean(r.generation?.fallback_used));
      setMsgs((m) => [
        ...m,
        {
          id: `r${Date.now()}`,
          de: 'remedia',
          texto: textoDaResposta(r),
          hora: horaAgora(),
          aviso: r.card.aviso_preservacao_ato_medico,
          alerta: r.card.solicitou_automedicacao,
          deterministica,
          fontes,
          blocos: r.blocos ?? [],
          apoios,
        },
      ]);
    } catch (e) {
      setMsgs((m) => [...m, { id: `r${Date.now()}`, de: 'remedia', texto: mensagemDeErro(e), hora: horaAgora() }]);
    } finally {
      setPensando(false);
      rolar();
    }
  }

  function renderMsg(m: Msg) {
    if (m.de === 'eu') return <BolhaEu key={m.id} texto={m.texto} hora={m.hora} />;
    return (
      <BolhaRemedIA key={m.id} hora={m.hora}>
        {m.alerta && (
          <View className="mb-2 flex-row items-center gap-1.5">
            <Icon name="warning" size={18} color="error" />
            <Txt v="label-sm" upper className="text-error">
              Não tome remédio por conta própria
            </Txt>
          </View>
        )}
        <Txt v="body-md" className="text-on-surface">
          {m.texto}
        </Txt>

        {m.apoios && m.apoios.length > 0 && (
          <View className="mt-2.5 flex-row flex-wrap gap-2">
            {m.apoios.map((a) => (
              <Button
                key={a.id}
                label={a.label}
                icon="call"
                variant={a.urgente ? 'danger' : 'surface'}
                size="sm"
                onPress={() => Linking.openURL(a.tel)}
              />
            ))}
          </View>
        )}

        {m.blocos && m.blocos.length > 0 && (
          <GuidanceBlocksList
            blocos={m.blocos}
            territorio={territorio}
            onSelecionarApresentacao={(apresentacao) => void enviar(`Orientações para ${apresentacao}`)}
            onAbrirFarmacias={() => router.navigate('/farmacias')}
          />
        )}

        {m.deterministica && (
          <Txt v="label-sm" w="medium" className="mt-2 text-secondary">
            Resposta montada diretamente das normas locais do SUS (sem IA externa).
          </Txt>
        )}
        {m.fontes && m.fontes.length > 0 ? <FontesConsultadas fontes={m.fontes} /> : null}
        {m.aviso ? (
          <Txt v="label-sm" w="medium" className="mt-2 text-on-surface-variant">
            {m.aviso}
          </Txt>
        ) : null}
      </BolhaRemedIA>
    );
  }

  return (
    <View className="flex-1 bg-canvas">
      <AppHeader />
      <KeyboardAvoidingView className="flex-1" behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
        <ScrollView
          ref={scroll}
          className="flex-1"
          contentContainerClassName="gap-4 px-4 pt-3"
          contentContainerStyle={{ paddingBottom: 16 }}
          keyboardShouldPersistTaps="handled"
          showsVerticalScrollIndicator={false}>
          {/* Barra de emergência */}
          <View className="flex-row items-center justify-between gap-2 rounded-xl bg-surface-container-low px-3 py-2" style={shadow.sm}>
            <View className="flex-1 flex-row items-center gap-1.5">
              <Icon name="health_and_safety" size={18} />
              <Txt v="label-sm" upper className="flex-1 text-primary" numberOfLines={1}>
                Apoio imediato
              </Txt>
            </View>
            <Pressable
              onPress={() => Linking.openURL('tel:136')}
              className="flex-row items-center gap-1 rounded-full bg-surface-container-highest px-2.5 py-1 active:opacity-70">
              <Icon name="phone_in_talk" size={14} />
              <Txt v="label-sm" className="text-primary">
                Disque 136
              </Txt>
            </Pressable>
            <Pressable
              onPress={() => Linking.openURL('tel:192')}
              className="flex-row items-center gap-1 rounded-full bg-error-container px-2.5 py-1 active:opacity-70">
              <Icon name="ambulance" size={14} color="on-error-container" />
              <Txt v="label-sm" className="text-on-error-container">
                192 SAMU
              </Txt>
            </Pressable>
          </View>

          {/* Cartão da RemedIA */}
          <View className="gap-3 overflow-hidden rounded-2xl bg-surface-container-lowest p-4" style={shadow.md}>
            <View className="flex-row items-center gap-3">
              <LinearGradient
                colors={gradients.brandCard}
                start={{ x: 0, y: 0 }}
                end={{ x: 1, y: 1 }}
                className="h-12 w-12 items-center justify-center rounded-full">
                <Icon name="graphic_eq" size={26} color="on-primary" />
                <View className="absolute -bottom-0.5 -right-0.5 h-3.5 w-3.5 rounded-full border-2 border-surface-container-lowest bg-secondary" />
              </LinearGradient>
              <View className="flex-1">
                <View className="flex-row items-center gap-1.5">
                  <Txt v="title-md" className="text-primary">
                    RemedIA
                  </Txt>
                  <Pill label="SUS DF" tone="info" />
                </View>
                <Txt v="body-sm" className="text-on-surface-variant" numberOfLines={1}>
                  Orientação sobre acesso a remédios no SUS
                </Txt>
                <View className="flex-row items-center gap-1">
                  <PulseDot />
                  <Txt v="label-sm" w="medium" className="text-secondary">
                    Responde com base nas normas do SUS
                  </Txt>
                </View>
              </View>
            </View>

            <Pressable
              accessibilityRole="button"
              onPress={() => router.push('/perfil')}
              className="flex-row items-center justify-between gap-2 rounded-xl bg-surface-container-low px-3 py-2 active:opacity-80">
              <View className="flex-1 flex-row items-center gap-1.5">
                <Icon name="location_on" size={15} color="primary" />
                <Txt v="label-sm" className="flex-1 text-on-surface-variant" numberOfLines={1}>
                  {resumoTerritorio || 'Configure seu CEP e UBS no Perfil'}
                </Txt>
              </View>
              <Txt v="label-sm" className="text-primary">
                Alterar
              </Txt>
            </Pressable>
          </View>

          {/* Saudação */}
          <BolhaRemedIA hora={horaSaudacao}>
            <Txt v="body-md" className="text-on-surface">
              Olá{usuario?.nome ? ', ' : ''}
              {usuario?.nome ? (
                <Txt v="body-md" w="semibold" className="text-primary">
                  {usuario.nome}
                </Txt>
              ) : null}
              ! Sou a <Txt v="body-md" w="semibold" className="text-primary">RemedIA</Txt>. Posso explicar onde retirar
              remédios pelo SUS, quanto tempo vale uma receita e o que levar na farmácia. Não sou médica: não oriento
              dose nem troca de remédio.
            </Txt>
          </BolhaRemedIA>

          {msgs.map(renderMsg)}

          {pensando && (
            <View className="flex-row items-center gap-2.5">
              <AvatarRemedIA />
              <View className="flex-row items-center gap-2 rounded-2xl rounded-tl-sm bg-surface-container-lowest px-4 py-3" style={shadow.sm}>
                <ActivityIndicator size="small" color={colors.primary} />
                <Txt v="body-sm" className="text-on-surface-variant">
                  Consultando as normas...
                </Txt>
              </View>
            </View>
          )}

          {/* Sugestões */}
          <View className="gap-1.5 pt-1">
            <Txt v="label-sm" upper className="px-1 text-on-surface-variant">
              Perguntas rápidas
            </Txt>
            <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerClassName="gap-2 py-1">
              {SUGESTOES.map((s) => (
                <Pressable
                  key={s.texto}
                  onPress={() => enviar(s.texto)}
                  className="flex-row items-center gap-1.5 rounded-full bg-surface-container-lowest px-3.5 py-2 active:bg-surface-container-high"
                  style={shadow.sm}>
                  <Icon name={s.icon} size={16} color="secondary" />
                  <Txt v="label-md" className="text-primary">
                    {s.texto}
                  </Txt>
                </Pressable>
              ))}
            </ScrollView>
          </View>
        </ScrollView>

        {/* Barra de texto */}
        <View className="px-4 pb-2 pt-1" style={{ marginBottom: espacoTabBar }}>
          <View className="gap-2 rounded-2xl bg-surface-container-lowest p-2.5" style={shadow.lg}>
            <View className="flex-row items-center gap-2">
              <IconButton
                icon="mic"
                label="Falar com a RemedIA"
                onPress={() => toast('Perguntar por voz chega numa próxima versão.', 'mic')}
              />
              <TextInput
                value={texto}
                onChangeText={setTexto}
                onSubmitEditing={() => enviar()}
                returnKeyType="send"
                maxLength={500}
                accessibilityLabel="Escreva sua dúvida"
                placeholder="Escreva sua dúvida..."
                placeholderTextColor={colors['on-surface-variant']}
                className="h-11 flex-1 rounded-xl bg-surface-container-low px-3.5 font-sans text-body-md text-on-surface"
              />
              <IconButton
                icon="send"
                label="Enviar mensagem"
                size={44}
                color="on-secondary"
                className="rounded-xl bg-secondary"
                disabled={pensando}
                onPress={() => enviar()}
              />
            </View>
            <View className="flex-row items-center gap-1 px-1">
              <Icon name="verified_user" size={13} color="secondary" />
              <Txt v="label-sm" w="medium" className="text-on-surface-variant">
                Não escreva CPF, nome ou dados pessoais na pergunta
              </Txt>
            </View>
          </View>
        </View>
      </KeyboardAvoidingView>
    </View>
  );
}
