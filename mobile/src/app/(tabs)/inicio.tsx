import { router } from 'expo-router';
import { Alert, Pressable, View } from 'react-native';

import { Vazio } from '@/components/layout/form-screen';
import { Screen } from '@/components/layout/screen';
import { Icon } from '@/components/ui/icon';
import {
  Button,
  Card,
  IconButton,
  LinearGradient,
  Pill,
  PulseDot,
  SectionHeader,
  TimeBlock,
} from '@/components/ui/primitives';
import { Txt } from '@/components/ui/txt';
import { useApp } from '@/state/app-state';
import { type Consulta, porHorario, proximasConsultas, situacaoDose, situacaoReceita, textoMinutos } from '@/state/dados';
import { shadow } from '@/theme/shadows';
import { gradients } from '@/theme/gradients';
import { partesDaData } from '@/utils/datas';
import { extrairContextoTerritorial } from '@/utils/territorio';

function saudacao() {
  const h = new Date().getHours();
  if (h < 12) return 'Bom dia';
  if (h < 18) return 'Boa tarde';
  return 'Boa noite';
}

export default function Inicio() {
  const { usuario, remedios, receitas, consultas, doses, carregado, registrarDose, adiarDose, removerConsulta, toast } = useApp();
  const territorio = extrairContextoTerritorial(usuario);

  const hoje = porHorario(remedios).map((r) => ({ r, ...situacaoDose(r, doses[r.id]) }));
  const tomadas = hoje.filter((x) => x.situacao === 'tomada').length;
  const vencendo = receitas
    .map((rec) => ({ rec, ...situacaoReceita(rec) }))
    .filter((x) => x.status === 'vencendo')
    .sort((a, b) => a.diasRestantes - b.diasRestantes);
  const agenda = proximasConsultas(consultas).slice(0, 3);

  function confirmarRemocao(c: Consulta) {
    Alert.alert('Tirar da agenda?', `${c.titulo} em ${c.data} às ${c.hora}.`, [
      { text: 'Cancelar', style: 'cancel' },
      { text: 'Tirar', style: 'destructive', onPress: () => removerConsulta(c.id) },
    ]);
  }

  return (
    <Screen subtitle="Conectado">
      {/* Saudação + Cartão CNS */}
      <View className="gap-3">
        <View className="flex-row items-end justify-between">
          <View className="flex-1">
            <Txt v="label-sm" w="medium" upper className="text-on-surface-variant">
              Acompanhamento SUS
            </Txt>
            <Txt v="headline-lg-mobile" className="text-primary">
              {saudacao()}
              {usuario?.nome ? ', ' : ''}
              {usuario?.nome ? (
                <Txt v="headline-lg-mobile" w="semibold" className="text-primary">
                  {usuario.nome}
                </Txt>
              ) : null}
            </Txt>
          </View>
          <Pill label="Ativo" tone="success" dot upper />
        </View>

        <LinearGradient
          colors={gradients.brandHero}
          start={{ x: 0, y: 0 }}
          end={{ x: 1, y: 1 }}
          className="overflow-hidden rounded-xl"
          style={shadow.xl}>
          <View className="absolute bottom-6 right-3 opacity-10">
            <Icon name="health_and_safety" size={100} color="on-primary" />
          </View>
          <View className="gap-3 p-4">
            <View className="flex-row items-center gap-2">
              <Icon name="shield_person" size={20} color="tertiary-fixed" />
              <Txt v="label-sm" upper className="text-tertiary-fixed">
                Cartão Nacional de Saúde
              </Txt>
            </View>
            <View>
              <Txt v="label-sm" className="text-primary-fixed-dim/80">
                REGISTRO DO CIDADÃO
              </Txt>
              <Txt v="title-lg" w="medium" className="tracking-widest text-surface-container-lowest">
                {usuario?.cns || 'Não informado'}
              </Txt>
            </View>
          </View>
          <View className="flex-row items-center justify-between bg-primary/40 px-4 py-2">
            <View className="flex-1 flex-row items-center gap-1.5">
              <Icon name="location_on" size={15} color="secondary-fixed" />
              <Txt v="label-sm" className="text-surface-bright" numberOfLines={1}>
                {[
                  territorio.ubs_referencia || usuario?.ubs,
                  territorio.regiao_administrativa ? `${territorio.regiao_administrativa}, DF` : usuario?.cidade,
                  territorio.cep ? `CEP ${territorio.cep}` : '',
                ]
                  .filter(Boolean)
                  .join(' • ')}
              </Txt>
            </View>
            <Txt v="label-sm" className="text-tertiary-fixed">
              RemedIA
            </Txt>
          </View>
        </LinearGradient>
      </View>

      {/* Atalho para a RemedIA */}
      <Pressable
        accessibilityRole="button"
        onPress={() => router.navigate('/zelo')}
        className="flex-row items-center justify-between rounded-xl bg-surface-container-lowest p-3.5 active:bg-surface-container-low"
        style={shadow.md}>
        <View className="flex-1 flex-row items-center gap-3">
          <LinearGradient
            colors={gradients.brandCard}
            start={{ x: 0, y: 1 }}
            end={{ x: 1, y: 0 }}
            className="h-11 w-11 items-center justify-center rounded-xl">
            <Icon name="graphic_eq" size={24} color="tertiary-fixed" />
            <View className="absolute -right-0.5 -top-0.5">
              <PulseDot size={10} />
            </View>
          </LinearGradient>
          <View className="flex-1">
            <Txt v="title-md" className="text-primary">
              Fale com a RemedIA
            </Txt>
            <Txt v="body-sm" className="text-on-surface-variant" numberOfLines={1}>
              Dúvidas sobre seus remédios, receitas e consultas
            </Txt>
          </View>
        </View>
        <View className="ml-2 h-8 w-8 items-center justify-center rounded-full bg-surface-container">
          <Icon name="chat" size={18} />
        </View>
      </Pressable>

      {/* Receita perto de vencer (só aparece se houver) */}
      {vencendo[0] && (
        <LinearGradient
          colors={gradients.warmCard}
          start={{ x: 0, y: 0 }}
          end={{ x: 1, y: 0 }}
          className="overflow-hidden rounded-xl p-4"
          style={shadow.lg}>
          <View className="flex-row items-start justify-between">
            <View className="flex-1 flex-row items-center gap-2">
              <View className="h-7 w-7 items-center justify-center rounded-lg bg-tertiary">
                <Icon name="prescriptions" size={18} color="tertiary-fixed" />
              </View>
              <View>
                <Txt v="label-sm" upper className="text-on-tertiary-fixed-variant">
                  Renovação de Receita
                </Txt>
                <Txt v="title-md" className="leading-tight text-tertiary">
                  {vencendo[0].diasRestantes === 0
                    ? 'Vence hoje'
                    : `Vence em ${vencendo[0].diasRestantes} ${vencendo[0].diasRestantes === 1 ? 'dia' : 'dias'}`}
                </Txt>
              </View>
            </View>
            <Pill label="Urgente" tone="danger" upper />
          </View>
          <View className="mt-3 rounded-lg bg-surface-container-lowest/80 p-3">
            <Txt v="title-md" w="bold" className="text-primary">
              {vencendo[0].rec.medicamento}
            </Txt>
            <Txt v="body-sm" className="text-on-surface-variant">
              Válida até {vencendo[0].rec.validade}
              {vencendo.length > 1 ? ` • e mais ${vencendo.length - 1} vencendo` : ''}
            </Txt>
          </View>
          <View className="mt-3 flex-row gap-2">
            <Button
              label="Ver receitas"
              icon="prescriptions"
              iconColor="tertiary-fixed"
              className="flex-1"
              onPress={() => router.navigate('/receitas')}
            />
          </View>
        </LinearGradient>
      )}

      {/* Remédios de hoje */}
      <View className="gap-3">
        <SectionHeader
          icon="pace"
          title="Seus Remédios de Hoje"
          right={
            hoje.length > 0 ? (
              <Txt v="label-md" upper className="text-on-surface-variant">
                {tomadas} de {hoje.length}
              </Txt>
            ) : undefined
          }
        />

        {carregado && hoje.length === 0 && (
          <Vazio
            icon="medication"
            titulo="Você ainda não cadastrou remédios"
            texto="Cadastre o remédio e o horário. Avisamos todo dia na hora certa.">
            <Button label="Adicionar remédio" icon="add" onPress={() => router.push('/novo-remedio')} />
          </Vazio>
        )}

        {hoje.map(({ r, situacao, minutos }) => {
          if (situacao === 'atrasada' || situacao === 'adiada') {
            return (
              <View key={r.id} className="rounded-xl bg-error-container p-4" style={shadow.md}>
                <View className="flex-row items-start justify-between gap-2">
                  <View className="flex-1 flex-row items-start gap-3">
                    <TimeBlock time={r.horario} className="bg-error" textClass="text-on-error" />
                    <View className="flex-1">
                      <Txt v="title-md" w="bold" className="text-on-error-container">
                        {r.nome}
                      </Txt>
                      <View className="mt-1 flex-row items-center gap-1.5">
                        <Icon name={situacao === 'adiada' ? 'snooze' : 'timer_off'} size={18} color="error" />
                        <Txt v="body-sm" w="semibold" className="text-error">
                          {situacao === 'adiada' ? 'Adiado por 15 min' : `Atrasado ${textoMinutos(minutos)}`}
                        </Txt>
                      </View>
                      {r.instrucao ? (
                        <Txt v="label-sm" w="medium" className="mt-0.5 text-on-surface-variant">
                          {r.instrucao}
                        </Txt>
                      ) : null}
                    </View>
                  </View>
                  {r.prioridade && <Pill label="Alta prioridade" tone="danger" upper />}
                </View>
                <View className="mt-4 flex-row gap-2">
                  <Button label="Confirmar que tomei" icon="check" variant="success" className="flex-1" onPress={() => registrarDose(r.id)} />
                  <Button label="+15m" icon="snooze" variant="white" onPress={() => adiarDose(r.id)} />
                </View>
              </View>
            );
          }
          const tomada = situacao === 'tomada';
          return (
            <Card key={r.id} className="flex-row items-start justify-between">
              <View className="flex-1 flex-row items-start gap-3">
                <TimeBlock
                  time={r.horario}
                  className={tomada ? 'bg-secondary-container' : 'bg-surface-container'}
                  textClass={tomada ? 'text-on-secondary-container' : 'text-primary'}
                />
                <View className="flex-1">
                  <View className="flex-row items-center gap-1.5">
                    <Txt v="title-md" className="shrink text-primary" numberOfLines={1}>
                      {r.nome}
                    </Txt>
                    {r.dose ? <Pill label={r.dose} /> : null}
                  </View>
                  <View className="mt-1 flex-row items-center gap-1.5">
                    <Icon name={tomada ? 'check_circle' : 'schedule'} size={16} color={tomada ? 'secondary' : 'on-surface-variant'} />
                    <Txt v="body-sm" w="medium" className={tomada ? 'text-secondary' : 'text-on-surface-variant'}>
                      {tomada ? `Tomado às ${doses[r.id]?.hora}` : textoMinutos(minutos)}
                    </Txt>
                  </View>
                </View>
              </View>
              <Pill label={tomada ? 'Registrado' : 'Aguardando'} tone={tomada ? 'success' : 'neutral'} upper />
            </Card>
          );
        })}
      </View>

      {/* Agenda clínica */}
      <View className="gap-3">
        <SectionHeader
          icon="event_upcoming"
          title="Agenda Clínica & Exames"
          right={
            <Pressable onPress={() => router.push('/nova-consulta')} hitSlop={8}>
              <Txt v="label-md" className="text-primary">
                + Adicionar
              </Txt>
            </Pressable>
          }
        />
        {carregado && agenda.length === 0 && (
          <Vazio icon="event" titulo="Nada marcado" texto="Quando marcar consulta ou exame na UBS, guarde aqui. Avisamos na véspera." />
        )}
        {agenda.map(({ c, data }) => {
          const exame = c.tipo === 'exame';
          const p = partesDaData(data);
          const detalhe = [c.local, c.observacao].filter(Boolean).join(' • ');
          return (
            <Card key={c.id} className="flex-row items-center">
              <View className={`mr-3 h-14 w-12 items-center justify-center rounded-xl ${exame ? 'bg-tertiary-container' : 'bg-primary'}`}>
                <Txt v="label-sm" className={exame ? 'text-tertiary-fixed' : 'text-primary-fixed-dim'}>
                  {p.diaSemana}
                </Txt>
                <Txt v="title-lg" w="bold" className={`leading-none ${exame ? 'text-on-tertiary-container' : 'text-on-primary'}`}>
                  {p.dia}
                </Txt>
                <Txt v="label-sm" className={exame ? 'text-tertiary-fixed' : 'text-primary-fixed-dim'}>
                  {p.mes}
                </Txt>
              </View>
              <View className="flex-1">
                <View className="flex-row items-center justify-between">
                  <Pill label={c.especialidade || (exame ? 'Exame' : 'Consulta')} tone={exame ? 'gold' : 'info'} upper />
                  <Txt v="label-md" className={exame ? 'text-tertiary' : 'text-primary'}>
                    {c.hora}
                  </Txt>
                </View>
                <Txt v="title-md" className="mt-0.5 text-primary" numberOfLines={1}>
                  {c.titulo}
                </Txt>
                {detalhe ? (
                  <View className="flex-row items-center gap-1">
                    <Icon name={exame ? 'info' : 'apartment'} size={14} color="secondary" />
                    <Txt v="body-sm" className="text-on-surface-variant" numberOfLines={1}>
                      {detalhe}
                    </Txt>
                  </View>
                ) : null}
              </View>
              <IconButton
                icon="delete_outline"
                label="Tirar da agenda"
                size={32}
                iconSize={18}
                color="on-surface-variant"
                className="ml-2 bg-surface-container"
                onPress={() => confirmarRemocao(c)}
              />
            </Card>
          );
        })}
      </View>

      {/* Remédio em Casa */}
      <View className="flex-row items-center justify-between rounded-xl bg-surface-container p-4">
        <View className="flex-1 flex-row items-center gap-3">
          <View className="h-10 w-10 items-center justify-center rounded-full bg-surface-container-lowest" style={shadow.sm}>
            <Icon name="local_shipping" size={20} />
          </View>
          <View className="flex-1">
            <Txt v="title-md" className="leading-tight text-primary">
              Remédio em Casa
            </Txt>
            <Txt v="body-sm" className="text-on-surface-variant">
              Entrega gratuita pelo SUS na sua casa
            </Txt>
          </View>
        </View>
        <Button label="Saiba mais" size="sm" onPress={() => toast('O acompanhamento de entregas chega numa próxima versão.', 'local_shipping')} />
      </View>
    </Screen>
  );
}
