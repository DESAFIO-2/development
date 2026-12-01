import * as Haptics from 'expo-haptics';
import { router } from 'expo-router';
import { useState } from 'react';
import { Alert, Platform, Pressable, View } from 'react-native';

import { Vazio } from '@/components/layout/form-screen';
import { Screen } from '@/components/layout/screen';
import { Icon } from '@/components/ui/icon';
import { Button, IconButton, LinearGradient, Pill, PulseDot } from '@/components/ui/primitives';
import { Txt } from '@/components/ui/txt';
import { useApp } from '@/state/app-state';
import { porHorario, type RegistroDose, type Remedio, situacaoDose, textoMinutos } from '@/state/dados';
import { accentBorder, shadow } from '@/theme/shadows';
import { colors } from '@/theme/tokens';
import { dispararAlertaDose } from '@/utils/alarms';

type Filtro = 'all' | 'priority' | 'continuous';

const ESTOQUE_BAIXO = 5;

function Ribbon() {
  return (
    <LinearGradient
      colors={[colors.tertiary, colors['tertiary-fixed-dim'], colors.tertiary]}
      start={{ x: 0, y: 0 }}
      end={{ x: 1, y: 0 }}
      className="absolute inset-x-0 top-0 h-1"
    />
  );
}

function Metrica({ icon, valor, label, destaque }: { icon: string; valor: number; label: string; destaque?: boolean }) {
  return (
    <View className={`flex-1 gap-1 rounded-xl p-3 ${destaque ? 'bg-tertiary-fixed/50' : 'bg-surface-container-lowest'}`} style={shadow.sm}>
      <View className="flex-row items-center justify-between">
        <Icon name={icon} size={18} color={destaque ? 'on-tertiary-container' : 'primary'} />
        <Txt v="headline-sm" className={destaque ? 'text-on-tertiary-container' : 'text-primary'}>
          {String(valor).padStart(2, '0')}
        </Txt>
      </View>
      <Txt v="label-sm" w="medium" className={`leading-tight ${destaque ? 'text-tertiary-container' : 'text-on-surface-variant'}`}>
        {label}
      </Txt>
    </View>
  );
}

function RemedioCard({
  r,
  registro,
  onTomei,
  onTestar,
  onRemover,
}: {
  r: Remedio;
  registro?: RegistroDose;
  onTomei: () => void;
  onTestar: () => void;
  onRemover: () => void;
}) {
  const s = situacaoDose(r, registro);
  const tomada = s.situacao === 'tomada';
  const status =
    s.situacao === 'tomada'
      ? `tomada às ${registro?.hora} ✓`
      : s.situacao === 'adiada'
        ? 'adiada 15 min'
        : s.situacao === 'atrasada'
          ? `atrasada ${textoMinutos(s.minutos)}`
          : textoMinutos(s.minutos);
  const corStatus = tomada ? 'text-secondary' : s.situacao === 'atrasada' ? 'text-error' : 'text-on-surface-variant';
  const estoqueBaixo = r.estoque !== undefined && r.estoque <= ESTOQUE_BAIXO;

  return (
    <View
      className="gap-3 overflow-hidden rounded-xl bg-surface-container-lowest p-4"
      style={[r.prioridade ? shadow.lg : shadow.sm, accentBorder(r.prioridade ? 0.3 : 0.22)]}>
      {r.prioridade && <Ribbon />}
      <View className="flex-row items-start justify-between gap-2 pt-1">
        <View className="flex-1 flex-row items-center gap-3">
          <View
            className={`h-12 w-12 items-center justify-center rounded-xl ${r.prioridade ? 'bg-tertiary-container' : 'bg-surface-container-high'}`}>
            <Icon name="pill" size={24} color={r.prioridade ? 'tertiary-fixed' : 'primary'} />
          </View>
          <View className="flex-1">
            <Pill label={r.prioridade ? 'Alta prioridade' : 'Uso contínuo'} tone={r.prioridade ? 'gold' : 'neutral'} upper />
            <Txt v="title-md" className="mt-0.5 text-primary">
              {r.nome}
            </Txt>
            {(r.dose || r.instrucao) && (
              <Txt v="body-sm" w="medium" className="text-on-surface-variant">
                {[r.dose, r.instrucao].filter(Boolean).join(' • ')}
              </Txt>
            )}
          </View>
        </View>
        <View className="items-end">
          <Txt v="label-sm" upper className="text-on-surface-variant">
            Todo dia
          </Txt>
          <Txt v="headline-sm" className="text-primary">
            {r.horario}
          </Txt>
          <Txt v="label-sm" w="medium" className={corStatus}>
            {status}
          </Txt>
        </View>
      </View>

      {r.estoque !== undefined && (
        <View className={`flex-row items-center justify-between rounded-lg p-3 ${estoqueBaixo ? 'bg-error-container/40' : 'bg-surface-container-low'}`}>
          <View className="flex-1 flex-row items-center gap-2">
            <Icon name={estoqueBaixo ? 'warning' : 'inventory_2'} size={18} color={estoqueBaixo ? 'error' : 'secondary'} />
            <Txt v="body-sm" className="text-on-surface">
              {r.estoque === 0 ? 'Acabou em casa' : `Restam ${r.estoque} em casa`}
            </Txt>
          </View>
          {estoqueBaixo && (
            <Pressable onPress={() => router.navigate('/farmacias')} hitSlop={8}>
              <Txt v="label-sm" className="text-primary underline">
                Onde retirar
              </Txt>
            </Pressable>
          )}
        </View>
      )}

      <View className="flex-row items-center gap-2">
        <Button
          label={tomada ? 'Registrado!' : 'Tomei agora'}
          icon={tomada ? 'verified' : 'done_all'}
          variant="success"
          className="flex-1"
          disabled={tomada}
          onPress={onTomei}
        />
        <IconButton icon="notifications_active" label={`Testar alarme de ${r.nome}`} size={44} className="bg-surface-container-high" onPress={onTestar} />
        <IconButton icon="delete_outline" label={`Remover ${r.nome}`} size={44} color="error" className="bg-surface-container-high" onPress={onRemover} />
      </View>
    </View>
  );
}

export default function Remedios() {
  const { remedios, doses, carregado, lembretesAtivos, registrarDose, removerRemedio, toast } = useApp();
  const [filtro, setFiltro] = useState<Filtro>('all');

  const lista = porHorario(remedios).filter(
    (r) => filtro === 'all' || (filtro === 'priority' ? r.prioridade : !r.prioridade),
  );
  const qtd = {
    todos: remedios.length,
    prioridade: remedios.filter((r) => r.prioridade).length,
    tomadasHoje: remedios.filter((r) => doses[r.id]?.estado === 'tomada').length,
  };

  const FILTROS: { id: Filtro; label: string }[] = [
    { id: 'all', label: `Todos (${qtd.todos})` },
    { id: 'priority', label: `Alta prioridade (${qtd.prioridade})` },
    { id: 'continuous', label: `Uso contínuo (${qtd.todos - qtd.prioridade})` },
  ];

  async function testarAlarme(r: Remedio) {
    if (!lembretesAtivos) {
      toast('Lembretes estão desativados em Perfil. Ative-os lá para receber notificações.', 'notifications_off');
      return;
    }
    if (Platform.OS !== 'web') Haptics.notificationAsync(Haptics.NotificationFeedbackType.Warning);
    const ok = await dispararAlertaDose({ id: r.id, nome: r.nome, dose: r.dose, horario: r.horario }, 5);
    toast(
      ok
        ? `Alarme de teste de ${r.nome} chega em 5 segundos (celular e pulseira).`
        : 'Não foi possível agendar. Verifique se as notificações estão permitidas.',
      ok ? 'volume_up' : 'notifications_off',
    );
  }

  function confirmarRemocao(r: Remedio) {
    Alert.alert(`Remover ${r.nome}?`, 'O alarme diário dele também para de tocar.', [
      { text: 'Cancelar', style: 'cancel' },
      { text: 'Remover', style: 'destructive', onPress: () => removerRemedio(r.id) },
    ]);
  }

  return (
    <Screen>
      {/* Título */}
      <View className="gap-2">
        <View className="flex-row flex-wrap items-center justify-between gap-2">
          <Pill label="Rotina de medicamentos" tone="neutral" upper className="bg-surface-container-high" />
          {qtd.todos > 0 && (
            <View className="flex-row items-center gap-1.5 rounded-full bg-secondary-container/40 px-2.5 py-1">
              <PulseDot />
              <Txt v="label-sm" className="text-on-secondary-container">
                Lembretes ativos
              </Txt>
            </View>
          )}
        </View>
        <Txt v="headline-lg-mobile" className="text-primary">
          Meus Remédios & Alarmes
        </Txt>
        <Txt v="body-sm" className="text-on-surface-variant">
          Acompanhamento diário dos seus remédios com alarmes na hora certa, no celular e na pulseira.
        </Txt>
      </View>

      {/* Métricas */}
      <View className="flex-row gap-2.5">
        <Metrica icon="medication" valor={qtd.todos} label="Remédios cadastrados" />
        <Metrica icon="priority_high" valor={qtd.prioridade} label="Alta prioridade" destaque />
        <Metrica icon="task_alt" valor={qtd.tomadasHoje} label="Tomados hoje" />
      </View>

      <Button
        label="Adicionar remédio"
        icon="add"
        iconColor="tertiary-fixed"
        variant="container"
        size="lg"
        style={{ boxShadow: '0 10px 25px rgba(0, 37, 77, 0.18)' }}
        onPress={() => router.push('/novo-remedio')}
      />

      {carregado && qtd.todos === 0 ? (
        <Vazio
          icon="medication"
          titulo="Nenhum remédio cadastrado"
          texto="Cadastre os remédios que você toma e o horário de cada um. A RemedIA avisa todo dia, no celular e na pulseira."
        />
      ) : (
        <>
          {/* Filtros */}
          <View className="flex-row flex-wrap gap-2">
            {FILTROS.map((f) => {
              const ativo = filtro === f.id;
              return (
                <Pressable
                  key={f.id}
                  accessibilityRole="tab"
                  accessibilityState={{ selected: ativo }}
                  onPress={() => setFiltro(f.id)}
                  className={`rounded-full px-4 py-2 ${ativo ? 'bg-primary' : 'bg-surface-container-high'}`}>
                  <Txt v="label-md" className={ativo ? 'text-on-primary' : 'text-on-surface-variant'}>
                    {f.label}
                  </Txt>
                </Pressable>
              );
            })}
          </View>

          <View className="gap-4">
            {lista.map((r) => (
              <RemedioCard
                key={r.id}
                r={r}
                registro={doses[r.id]}
                onTomei={() => registrarDose(r.id)}
                onTestar={() => testarAlarme(r)}
                onRemover={() => confirmarRemocao(r)}
              />
            ))}
            {lista.length === 0 && (
              <Txt v="body-sm" className="text-center text-on-surface-variant">
                Nenhum remédio neste filtro.
              </Txt>
            )}
          </View>
        </>
      )}

      {/* Pulseira */}
      <Pressable
        accessibilityRole="button"
        onPress={() => router.push('/alerta-pulseira')}
        className="flex-row items-center gap-3 rounded-xl bg-surface-container-lowest p-3.5 active:bg-surface-container-low"
        style={[shadow.sm, accentBorder(0.25)]}>
        <View className="h-11 w-11 items-center justify-center rounded-xl bg-primary">
          <Icon name="watch" size={24} color="tertiary-fixed" />
        </View>
        <View className="flex-1">
          <Txt v="title-md" className="text-primary">
            Alerta na pulseira
          </Txt>
          <Txt v="body-sm" className="text-on-surface-variant">
            Veja e teste o alerta mini que vibra no seu pulso
          </Txt>
        </View>
        <Icon name="chevron_right" size={22} color="on-surface-variant" />
      </Pressable>

      {/* Aviso de segurança */}
      <View className="gap-2.5 rounded-xl bg-surface-container-high p-4" style={[shadow.sm, accentBorder()]}>
        <View className="flex-row items-center gap-2">
          <View className="h-7 w-7 items-center justify-center rounded-full bg-primary">
            <Icon name="shield_with_heart" size={16} color="primary-fixed" />
          </View>
          <Txt v="title-md" serif className="flex-1 text-primary">
            Segurança do Paciente
          </Txt>
        </View>
        <Txt v="body-sm" className="text-on-surface-variant">
          Os alarmes tocam todo dia no horário cadastrado, mesmo sem internet, e também vibram na sua pulseira ou
          relógio. Não mude dose nem horário sem falar com o seu médico.
        </Txt>
      </View>
    </Screen>
  );
}
