import { router } from 'expo-router';
import { useState } from 'react';
import { Image } from 'expo-image';
import { Alert, Modal, Pressable, View } from 'react-native';

import { Screen } from '@/components/layout/screen';
import { Icon } from '@/components/ui/icon';
import { Vazio } from '@/components/layout/form-screen';
import { Button, Card, LinearGradient, Pill } from '@/components/ui/primitives';
import { Txt } from '@/components/ui/txt';
import { useApp } from '@/state/app-state';
import { type Receita, situacaoReceita, type StatusReceita } from '@/state/dados';
import { accentBorder, shadow } from '@/theme/shadows';
import { colors } from '@/theme/tokens';

type Filtro = 'ativas' | 'vencendo' | 'historico';

const STATUS = {
  ativa: { label: 'Válida', tone: 'success' as const, barra: 'bg-secondary' },
  vencendo: { label: 'Vence em breve', tone: 'warning' as const, barra: 'bg-on-tertiary-container' },
  vencida: { label: 'Vencida', tone: 'neutral' as const, barra: 'bg-outline' },
};

type ReceitaComStatus = Receita & { status: StatusReceita; diasRestantes: number; diasTotais: number };

/** Foto da receita em tela cheia, para mostrar no balcão da farmácia. */
function FotoEmTelaCheia({ uri, onFechar }: { uri: string | null; onFechar: () => void }) {
  return (
    <Modal visible={uri !== null} animationType="fade" onRequestClose={onFechar} statusBarTranslucent>
      <View className="flex-1 bg-black">
        {uri && (
          <Image source={{ uri }} contentFit="contain" style={{ flex: 1 }} accessibilityLabel="Foto da receita" />
        )}
        <View className="absolute inset-x-0 bottom-0 p-4 pb-10">
          <Button label="Fechar" icon="close" variant="white" onPress={onFechar} />
        </View>
      </View>
    </Modal>
  );
}

function ReceitaCard({
  r,
  onRenovar,
  onRemover,
  onVerFoto,
}: {
  r: ReceitaComStatus;
  onRenovar: () => void;
  onRemover: () => void;
  onVerFoto?: () => void;
}) {
  const st = STATUS[r.status];
  const pct = Math.max(0, Math.min(1, r.diasRestantes / r.diasTotais));
  const vencida = r.status === 'vencida';
  const medico = [r.medico, r.crm].filter(Boolean).join(' • ');
  return (
    <View
      className={`gap-3 overflow-hidden rounded-xl bg-surface-container-lowest p-4 ${vencida ? 'opacity-70' : ''}`}
      style={[r.status === 'vencendo' ? shadow.lg : shadow.sm, accentBorder(r.status === 'vencendo' ? 0.3 : 0.2)]}>
      {r.status === 'vencendo' && (
        <LinearGradient
          colors={[colors.tertiary, colors['tertiary-fixed-dim'], colors.tertiary]}
          start={{ x: 0, y: 0 }}
          end={{ x: 1, y: 0 }}
          className="absolute inset-x-0 top-0 h-1"
        />
      )}
      <View className="flex-row items-start justify-between gap-2">
        <View className="flex-1 flex-row items-start gap-3">
          <View className="h-11 w-11 items-center justify-center rounded-xl bg-surface-container-high">
            <Icon name="prescriptions" size={22} />
          </View>
          <View className="flex-1">
            <Txt v="title-md" className="text-primary">
              {r.medicamento}
            </Txt>
            {r.posologia ? (
              <Txt v="body-sm" className="text-on-surface-variant">
                {r.posologia}
              </Txt>
            ) : null}
          </View>
        </View>
        <Pill label={st.label} tone={st.tone} upper />
      </View>

      <View className="flex-row items-center gap-2 rounded-lg bg-surface-container-low px-3 py-2">
        <Icon name="stethoscope" size={16} color="secondary" />
        <Txt v="label-sm" w="medium" className="flex-1 text-on-surface" numberOfLines={1}>
          {medico || 'Médico não informado'}
        </Txt>
        <Txt v="label-sm" w="medium" className="text-on-surface-variant">
          {r.tipo}
        </Txt>
      </View>

      <View className="gap-1.5">
        <View className="flex-row items-center justify-between">
          <Txt v="label-sm" w="medium" className="text-on-surface-variant">
            Emitida {r.emitida}
          </Txt>
          <Txt
            v="label-sm"
            className={r.status === 'vencendo' ? 'text-on-tertiary-container' : vencida ? 'text-on-surface-variant' : 'text-secondary'}>
            {vencida ? `Venceu em ${r.validade}` : `Válida até ${r.validade} • ${r.diasRestantes} dias`}
          </Txt>
        </View>
        <View className="h-1.5 w-full overflow-hidden rounded-full bg-surface-container-highest">
          <View className={`h-1.5 rounded-full ${st.barra}`} style={{ width: `${pct * 100}%` }} />
        </View>
      </View>

      {onVerFoto && (
        <Button label="Ver foto da receita" icon="image" variant="container" onPress={onVerFoto} />
      )}

      <View className="flex-row gap-2">
        {r.status !== 'ativa' && (
          <Button label="Como renovar" icon="sync_saved_loc" className="flex-1" onPress={onRenovar} />
        )}
        <Button
          label="Remover"
          icon="delete_outline"
          iconColor="error"
          variant="surface"
          className={r.status === 'ativa' ? 'flex-1' : ''}
          onPress={onRemover}
        />
      </View>
    </View>
  );
}

export default function Receitas() {
  const { usuario, receitas: cadastradas, carregado, removerReceita, uriFotoReceita, toast } = useApp();
  const [filtro, setFiltro] = useState<Filtro>('ativas');
  const [fotoAberta, setFotoAberta] = useState<string | null>(null);

  const receitas: ReceitaComStatus[] = cadastradas
    .map((r) => ({ ...r, ...situacaoReceita(r) }))
    .sort((a, b) => a.diasRestantes - b.diasRestantes);

  function confirmarRemocao(r: Receita) {
    Alert.alert(`Remover a receita de ${r.medicamento}?`, 'Ela sai só deste aparelho.', [
      { text: 'Cancelar', style: 'cancel' },
      { text: 'Remover', style: 'destructive', onPress: () => removerReceita(r.id) },
    ]);
  }

  const lista = receitas.filter((r) =>
    filtro === 'ativas' ? r.status !== 'vencida' : filtro === 'vencendo' ? r.status === 'vencendo' : r.status === 'vencida',
  );
  const qtd = {
    ativas: receitas.filter((r) => r.status !== 'vencida').length,
    vencendo: receitas.filter((r) => r.status === 'vencendo').length,
    historico: receitas.filter((r) => r.status === 'vencida').length,
  };

  const FILTROS: { id: Filtro; label: string }[] = [
    { id: 'ativas', label: `Válidas (${qtd.ativas})` },
    { id: 'vencendo', label: `Vencendo (${qtd.vencendo})` },
    { id: 'historico', label: `Histórico (${qtd.historico})` },
  ];

  return (
    <Screen>
      {/* Título */}
      <View className="gap-2">
        <Pill label="Receitas digitais • SUS" upper className="bg-surface-container-high" />
        <Txt v="headline-lg-mobile" className="text-primary">
          Minhas Receitas
        </Txt>
        <Txt v="body-sm" className="text-on-surface-variant">
          Guarde suas receitas e saiba quando cada uma vence, para renovar a tempo na UBS.
        </Txt>
      </View>

      {/* Resumo */}
      <View className="flex-row gap-2.5">
        <Card className="flex-1 gap-1 p-3">
          <View className="flex-row items-center justify-between">
            <Icon name="task_alt" size={18} color="secondary" />
            <Txt v="headline-sm" className="text-primary">
              {String(qtd.ativas).padStart(2, '0')}
            </Txt>
          </View>
          <Txt v="label-sm" w="medium" className="text-on-surface-variant">
            Receitas válidas
          </Txt>
        </Card>
        <View className="flex-1 gap-1 rounded-xl bg-tertiary-fixed/50 p-3" style={shadow.sm}>
          <View className="flex-row items-center justify-between">
            <Icon name="schedule" size={18} color="on-tertiary-container" />
            <Txt v="headline-sm" className="text-on-tertiary-container">
              {String(qtd.vencendo).padStart(2, '0')}
            </Txt>
          </View>
          <Txt v="label-sm" w="medium" className="text-tertiary-container">
            Vencem em 7 dias
          </Txt>
        </View>
        <Card className="flex-1 gap-1 p-3">
          <View className="flex-row items-center justify-between">
            <Icon name="history" size={18} color="on-surface-variant" />
            <Txt v="headline-sm" className="text-primary">
              {String(qtd.historico).padStart(2, '0')}
            </Txt>
          </View>
          <Txt v="label-sm" w="medium" className="text-on-surface-variant">
            No histórico
          </Txt>
        </Card>
      </View>

      {/* Adicionar */}
      <Pressable
        accessibilityRole="button"
        onPress={() => router.push('/nova-receita')}
        className="flex-row items-center gap-3 rounded-xl border-2 border-dashed border-primary-fixed-dim bg-surface-container-low p-4 active:opacity-80">
        <View className="h-11 w-11 items-center justify-center rounded-xl bg-primary">
          <Icon name="post_add" size={22} color="tertiary-fixed" />
        </View>
        <View className="flex-1">
          <Txt v="title-md" className="text-primary">
            Adicionar receita
          </Txt>
          <Txt v="body-sm" className="text-on-surface-variant">
            Leia o PDF, tire uma foto ou copie os dados. Avisamos antes de vencer
          </Txt>
        </View>
        <Icon name="add_circle" size={22} />
      </Pressable>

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

      <View className="gap-3.5">
        {lista.map((r) => {
          // Nulo se a receita não tem foto ou o arquivo não existe mais no aparelho.
          const uriFoto = r.foto ? uriFotoReceita(r.foto) : null;
          return (
            <ReceitaCard
              key={r.id}
              r={r}
              onRenovar={() =>
                toast(
                  `Leve a receita e um documento com foto na ${usuario?.ubs || 'sua UBS'} e peça a renovação.`,
                  'sync_saved_loc',
                )
              }
              onRemover={() => confirmarRemocao(r)}
              onVerFoto={uriFoto ? () => setFotoAberta(uriFoto) : undefined}
            />
          );
        })}
        {carregado && cadastradas.length === 0 && (
          <Vazio
            icon="prescriptions"
            titulo="Nenhuma receita guardada"
            texto="Adicione suas receitas para saber quando cada uma vence e renovar a tempo."
          />
        )}
        {cadastradas.length > 0 && lista.length === 0 && (
          <Card className="items-center gap-2 py-8">
            <Icon name="inbox" size={32} color="outline" />
            <Txt v="body-md" className="text-on-surface-variant">
              Nenhuma receita aqui.
            </Txt>
          </Card>
        )}
      </View>

      {/* Guia de validade */}
      <View className="gap-2.5 rounded-xl bg-surface-container-high p-4" style={[shadow.sm, accentBorder()]}>
        <View className="flex-row items-center gap-2">
          <View className="h-7 w-7 items-center justify-center rounded-full bg-primary">
            <Icon name="info" size={16} color="primary-fixed" />
          </View>
          <Txt v="title-md" serif className="flex-1 text-primary">
            Quanto tempo vale uma receita?
          </Txt>
        </View>
        {[
          ['Uso contínuo (pressão, diabetes)', 'Até 180 dias na Farmácia Popular'],
          ['Antibióticos', '10 dias a partir da emissão'],
          ['Controle especial', 'Em geral 30 dias a partir da emissão'],
        ].map(([t, d]) => (
          <View key={t} className="flex-row items-center gap-2.5 rounded-lg bg-surface-container-lowest p-2.5">
            <Icon name="schedule" size={18} color="secondary" />
            <View className="flex-1">
              <Txt v="label-lg" className="text-primary">
                {t}
              </Txt>
              <Txt v="body-sm" className="text-on-surface-variant">
                {d}
              </Txt>
            </View>
          </View>
        ))}
        <Txt v="label-sm" w="medium" className="text-on-surface-variant">
          Na dúvida, confirme com o farmacêutico ou com a sua UBS.
        </Txt>
      </View>

      <FotoEmTelaCheia uri={fotoAberta} onFechar={() => setFotoAberta(null)} />
    </Screen>
  );
}
