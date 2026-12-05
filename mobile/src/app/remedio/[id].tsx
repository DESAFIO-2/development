import * as Haptics from 'expo-haptics';
import { router, useLocalSearchParams } from 'expo-router';
import { useEffect } from 'react';
import { Alert, Platform, ScrollView, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { BackHeader } from '@/components/layout/app-header';
import { Icon } from '@/components/ui/icon';
import { Button, Pill } from '@/components/ui/primitives';
import { Txt } from '@/components/ui/txt';
import { useApp } from '@/state/app-state';
import { situacaoDose, textoMinutos } from '@/state/dados';
import { accentBorder, shadow } from '@/theme/shadows';
import { dispararAlertaDose } from '@/utils/alarms';

const ESTOQUE_BAIXO = 5;

function Linha({ icon, rotulo, valor, cor = 'text-on-surface' }: { icon: string; rotulo: string; valor: string; cor?: string }) {
  return (
    <View className="flex-row items-center gap-3 py-2.5">
      <Icon name={icon} size={20} color="on-surface-variant" />
      <Txt v="body-md" className="w-24 text-on-surface-variant">
        {rotulo}
      </Txt>
      <Txt v="body-md" w="medium" className={`flex-1 ${cor}`}>
        {valor}
      </Txt>
    </View>
  );
}

/** Detalhe de um remédio, aberto ao tocar no cartão da lista (modal). */
export default function RemedioDetalhe() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const insets = useSafeAreaInsets();
  const { remedios, doses, carregado, lembretesAtivos, registrarDose, removerRemedio, toast } = useApp();
  const r = remedios.find((x) => x.id === id);

  // Remédio removido (aqui ou em outro lugar) ou link velho: volta para a lista.
  useEffect(() => {
    if (carregado && !r) router.back();
  }, [carregado, r]);

  if (!r) return null;

  const registro = doses[r.id];
  const s = situacaoDose(r, registro);
  const tomada = s.situacao === 'tomada';
  const status =
    s.situacao === 'tomada'
      ? `Tomada às ${registro?.hora}`
      : s.situacao === 'adiada'
        ? 'Adiada 15 min'
        : s.situacao === 'atrasada'
          ? `Atrasada ${textoMinutos(s.minutos)}`
          : `Próxima ${textoMinutos(s.minutos)}`;
  const corStatus = tomada ? 'text-secondary' : s.situacao === 'atrasada' ? 'text-error' : 'text-on-surface';
  const estoqueBaixo = r.estoque !== undefined && r.estoque <= ESTOQUE_BAIXO;

  async function testarAlarme() {
    if (!r) return;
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

  function confirmarRemocao() {
    if (!r) return;
    Alert.alert(`Remover ${r.nome}?`, 'O alarme diário dele também para de tocar.', [
      { text: 'Cancelar', style: 'cancel' },
      { text: 'Remover', style: 'destructive', onPress: () => removerRemedio(r.id) },
    ]);
  }

  return (
    <View className="flex-1 bg-canvas">
      <BackHeader title="Detalhes do remédio" />
      <ScrollView contentContainerClassName="gap-4 px-4 pt-4" contentContainerStyle={{ paddingBottom: insets.bottom + 24 }}>
        <View className="gap-1 rounded-xl bg-surface-container-lowest p-4" style={[shadow.sm, accentBorder(r.prioridade ? 0.3 : 0.22)]}>
          <Pill label={r.prioridade ? 'Alta prioridade' : 'Uso contínuo'} tone={r.prioridade ? 'gold' : 'neutral'} upper />
          <Txt v="headline-sm" className="mt-1 text-primary">
            {r.nome}
          </Txt>
          {!!r.dose && (
            <Txt v="title-md" w="medium" className="text-on-surface-variant">
              {r.dose}
            </Txt>
          )}
        </View>

        <View className="rounded-xl bg-surface-container-lowest px-4 py-1.5" style={shadow.sm}>
          <Linha icon="schedule" rotulo="Horário" valor={`Todo dia às ${r.horario}`} />
          <Linha icon="today" rotulo="Hoje" valor={status} cor={corStatus} />
          {!!r.instrucao && <Linha icon="info" rotulo="Como tomar" valor={r.instrucao} />}
          {r.estoque !== undefined && (
            <Linha
              icon={estoqueBaixo ? 'warning' : 'inventory_2'}
              rotulo="Em casa"
              valor={r.estoque === 0 ? 'Acabou' : `Restam ${r.estoque}`}
              cor={estoqueBaixo ? 'text-error' : 'text-on-surface'}
            />
          )}
        </View>

        {estoqueBaixo && (
          <Button label="Onde retirar" icon="location_on" variant="white" style={shadow.sm} onPress={() => router.navigate('/farmacias')} />
        )}

        <Button
          label={tomada ? 'Registrado!' : 'Tomei agora'}
          icon={tomada ? 'verified' : 'done_all'}
          variant="success"
          size="lg"
          disabled={tomada}
          onPress={() => registrarDose(r.id)}
        />
        <Button label="Testar alarme" icon="notifications_active" variant="white" style={shadow.sm} onPress={testarAlarme} />
        <Button label="Remover remédio" icon="delete_outline" variant="white" iconColor="error" style={shadow.sm} onPress={confirmarRemocao} />

        <Txt v="body-sm" className="text-center text-on-surface-variant">
          Não mude dose nem horário sem falar com o seu médico.
        </Txt>
      </ScrollView>
    </View>
  );
}
