import { router } from 'expo-router';
import { ScrollView, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { BackHeader } from '@/components/layout/app-header';
import { Icon } from '@/components/ui/icon';
import { Button, Card, Pill } from '@/components/ui/primitives';
import { Txt } from '@/components/ui/txt';
import { DATA_VIGENCIA_TERMO_LGPD, SECOES_TERMO_LGPD, VERSAO_TERMO_LGPD } from '@/legal/termoLgpd';
import { useApp } from '@/state/app-state';

/**
 * Leitura integral do Termo de Uso e Política de Privacidade (F05).
 * Acessível tanto no cadastro (!logado) quanto em Perfil (logado); nunca aceita automaticamente.
 */
export default function TermosLgpd() {
  const insets = useSafeAreaInsets();
  const { usuario } = useApp();

  function voltar() {
    if (router.canGoBack()) router.back();
    else router.replace(usuario ? '/perfil' : '/cadastro');
  }

  return (
    <View className="flex-1 bg-canvas">
      <BackHeader title="Termos e Privacidade" onBack={voltar} />
      <ScrollView
        contentContainerClassName="gap-4 px-4 pt-4"
        contentContainerStyle={{ paddingBottom: insets.bottom + 24 }}>
        <View className="gap-2">
          <Pill label={`Versão ${VERSAO_TERMO_LGPD} • Vigência ${DATA_VIGENCIA_TERMO_LGPD}`} tone="info" upper />
          <Txt v="headline-sm" className="text-primary">
            Termo de Uso e Política de Privacidade (LGPD)
          </Txt>
          <Txt v="body-sm" className="text-on-surface-variant">
            Leia abaixo como suas informações são tratadas neste aplicativo e na API. Abrir esta tela apenas permite
            a leitura e não registra aceite automático.
          </Txt>
        </View>

        {SECOES_TERMO_LGPD.map((secao) => (
          <Card key={secao.id} className="gap-1.5 px-4 py-3.5">
            <Txt v="title-md" className="text-primary">
              {secao.titulo}
            </Txt>
            <Txt v="body-sm" className="leading-relaxed text-on-surface">
              {secao.corpo}
            </Txt>
          </Card>
        ))}

        <View className="flex-row items-start gap-2.5 rounded-xl bg-surface-container p-4">
          <Icon name="verified_user" size={20} color="secondary" />
          <Txt v="body-sm" className="flex-1 text-on-surface-variant">
            Para aceitar ou revogar o consentimento, use os controles explícitos no passo final do cadastro ou na tela
            Meu Perfil.
          </Txt>
        </View>

        <Button label="Voltar" icon="arrow_back" variant="surface" onPress={voltar} />
      </ScrollView>
    </View>
  );
}
