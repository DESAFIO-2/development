import { router } from 'expo-router';
import { useState } from 'react';
import { Pressable, View } from 'react-native';

import { Vazio } from '@/components/layout/form-screen';
import { Screen } from '@/components/layout/screen';
import { Icon } from '@/components/ui/icon';
import { Button, LinearGradient, Pill, PulseDot } from '@/components/ui/primitives';
import { Txt } from '@/components/ui/txt';
import { useApp } from '@/state/app-state';
import { porHorario, type Remedio } from '@/state/dados';
import { accentBorder, shadow } from '@/theme/shadows';
import { colors } from '@/theme/tokens';

type Filtro = 'all' | 'priority' | 'continuous';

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

/**
 * Cartão enxuto: nome, dose e o "Tomei" (ação do dia a dia). Horário, estoque e
 * as outras ações ficam no detalhe. Abrir e Tomei são áreas irmãs, não aninhadas,
 * para o leitor de tela achar o botão.
 */
function RemedioCard({
  r,
  tomadaHoje,
  onAbrir,
  onTomei,
}: {
  r: Remedio;
  tomadaHoje: boolean;
  onAbrir: () => void;
  onTomei: () => void;
}) {
  const abrir = `${r.nome}${r.dose ? `, ${r.dose}` : ''}. Toque para ver os detalhes.`;
  return (
    <View
      className="flex-row items-center gap-2 overflow-hidden rounded-xl bg-surface-container-lowest py-3 pl-4 pr-2"
      style={[r.prioridade ? shadow.lg : shadow.sm, accentBorder(r.prioridade ? 0.3 : 0.22)]}>
      {r.prioridade && <Ribbon />}
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={abrir}
        onPress={onAbrir}
        className="flex-1 flex-row items-center gap-3 py-1 active:opacity-70">
        <View className="flex-1">
          <Txt v="title-md" className="text-primary">
            {r.nome}
          </Txt>
          {!!r.dose && (
            <Txt v="body-md" w="medium" className="text-on-surface-variant">
              {r.dose}
            </Txt>
          )}
        </View>
      </Pressable>
      <Button
        label={tomadaHoje ? 'Tomado' : 'Tomei'}
        icon={tomadaHoje ? 'verified' : 'done_all'}
        variant="success"
        size="sm"
        disabled={tomadaHoje}
        accessibilityLabel={tomadaHoje ? `${r.nome} já tomado hoje` : `Registrar que tomei ${r.nome} agora`}
        onPress={onTomei}
      />
      <Pressable accessibilityRole="button" accessibilityLabel={abrir} onPress={onAbrir} hitSlop={8} className="p-1 active:opacity-70">
        <Icon name="chevron_right" size={24} color="on-surface-variant" />
      </Pressable>
    </View>
  );
}

export default function Remedios() {
  const { remedios, doses, carregado, registrarDose } = useApp();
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
                tomadaHoje={doses[r.id]?.estado === 'tomada'}
                onAbrir={() => router.push({ pathname: '/remedio/[id]', params: { id: r.id } })}
                onTomei={() => registrarDose(r.id)}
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
