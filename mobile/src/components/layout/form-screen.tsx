import { KeyboardAvoidingView, Platform, Pressable, ScrollView, Switch, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { BackHeader } from '@/components/layout/app-header';
import { Icon } from '@/components/ui/icon';
import { Txt } from '@/components/ui/txt';
import { colors } from '@/theme/tokens';

/** Tela de formulário empilhada: cabeçalho com voltar, rolagem e teclado. */
export function FormScreen({ title, intro, children }: { title: string; intro?: string; children: React.ReactNode }) {
  const insets = useSafeAreaInsets();
  return (
    <KeyboardAvoidingView className="flex-1 bg-canvas" behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <BackHeader title={title} />
      <ScrollView
        keyboardShouldPersistTaps="handled"
        contentContainerClassName="gap-4 px-4 pt-4"
        contentContainerStyle={{ paddingBottom: insets.bottom + 24 }}>
        {intro && (
          <Txt v="body-md" className="text-on-surface-variant">
            {intro}
          </Txt>
        )}
        {children}
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

/** Escolha única em pílulas (ex.: tipo de receita). */
export function Opcoes<T extends string>({
  label,
  opcoes,
  valor,
  onChange,
}: {
  label: string;
  opcoes: { id: T; label: string; icon?: string }[];
  valor: T;
  onChange: (v: T) => void;
}) {
  return (
    <View className="gap-1.5">
      <Txt v="label-md" upper className="text-on-surface-variant">
        {label}
      </Txt>
      <View className="flex-row flex-wrap gap-2">
        {opcoes.map((o) => {
          const ativo = o.id === valor;
          return (
            <Pressable
              key={o.id}
              accessibilityRole="radio"
              accessibilityState={{ checked: ativo }}
              onPress={() => onChange(o.id)}
              className={`flex-row items-center gap-1.5 rounded-full px-4 py-2.5 ${ativo ? 'bg-primary' : 'bg-surface-container-high'}`}>
              {o.icon && <Icon name={o.icon} size={16} color={ativo ? 'on-primary' : 'on-surface-variant'} />}
              <Txt v="label-md" className={ativo ? 'text-on-primary' : 'text-on-surface-variant'}>
                {o.label}
              </Txt>
            </Pressable>
          );
        })}
      </View>
    </View>
  );
}

/** Linha com interruptor (ex.: alta prioridade). */
export function Interruptor({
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
    <View className="flex-row items-center justify-between gap-3 rounded-xl bg-surface-container-lowest p-3.5">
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

/** Estado vazio com chamada para cadastrar. */
export function Vazio({
  icon,
  titulo,
  texto,
  children,
}: {
  icon: string;
  titulo: string;
  texto: string;
  children?: React.ReactNode;
}) {
  return (
    <View className="items-center gap-2 rounded-xl border-2 border-dashed border-outline-variant bg-surface-container-low px-5 py-7">
      <View className="h-12 w-12 items-center justify-center rounded-full bg-surface-container-high">
        <Icon name={icon} size={26} color="on-surface-variant" />
      </View>
      <Txt v="title-md" className="text-center text-primary">
        {titulo}
      </Txt>
      <Txt v="body-sm" className="text-center text-on-surface-variant">
        {texto}
      </Txt>
      {children && <View className="mt-2 w-full">{children}</View>}
    </View>
  );
}
