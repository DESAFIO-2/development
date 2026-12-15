import '../global.css';

import {
  Newsreader_400Regular,
  Newsreader_500Medium,
  Newsreader_600SemiBold,
} from '@expo-google-fonts/newsreader';
import {
  PlusJakartaSans_400Regular,
  PlusJakartaSans_500Medium,
  PlusJakartaSans_600SemiBold,
  PlusJakartaSans_700Bold,
} from '@expo-google-fonts/plus-jakarta-sans';
import { useFonts } from 'expo-font';
import { Stack } from 'expo-router';
import * as SplashScreen from 'expo-splash-screen';
import { StatusBar } from 'expo-status-bar';
import * as Notifications from 'expo-notifications';
import { useEffect } from 'react';
import { Platform } from 'react-native';

import { AppStateProvider, useApp } from '@/state/app-state';
import { colors } from '@/theme/tokens';
import { ACAO_ADIAR, ACAO_TOMEI, configurarAlarmes } from '@/utils/alarms';

SplashScreen.preventAutoHideAsync();

function RootNavigator() {
  const { usuario, registrarDose, adiarDose } = useApp();
  const logado = usuario !== null;

  // Respostas tocadas na notificação (no celular ou na pulseira/relógio).
  useEffect(() => {
    if (Platform.OS === 'web') return;
    configurarAlarmes().catch(() => console.warn('[alarmes] configuração indisponível.'));
    const sub = Notifications.addNotificationResponseReceivedListener((resp) => {
      const { medId, nome } = (resp.notification.request.content.data ?? {}) as { medId?: string; nome?: string };
      if (!medId) return;
      if (resp.actionIdentifier === ACAO_TOMEI) registrarDose(medId, nome);
      if (resp.actionIdentifier === ACAO_ADIAR) adiarDose(medId);
    });
    return () => sub.remove();
  }, [registrarDose, adiarDose]);

  return (
    <Stack screenOptions={{ headerShown: false, contentStyle: { backgroundColor: colors.canvas } }}>
      <Stack.Protected guard={!logado}>
        <Stack.Screen name="(auth)" />
      </Stack.Protected>
      <Stack.Protected guard={logado}>
        <Stack.Screen name="(tabs)" />
        <Stack.Screen name="notificacoes" />
        <Stack.Screen name="perfil" />
        <Stack.Screen name="alerta-pulseira" options={{ presentation: 'modal' }} />
        <Stack.Screen name="remedio/[id]" options={{ presentation: 'modal' }} />
        <Stack.Screen name="novo-remedio" />
        <Stack.Screen name="nova-receita" />
        <Stack.Screen name="nova-consulta" />
      </Stack.Protected>
      {/* Leitura integral do termo LGPD precisa abrir tanto antes do login/cadastro quanto no Perfil. */}
      <Stack.Screen name="termos-lgpd" options={{ presentation: 'modal' }} />
    </Stack>
  );
}

export default function RootLayout() {
  const [fontsLoaded, fontError] = useFonts({
    Newsreader_400Regular,
    Newsreader_500Medium,
    Newsreader_600SemiBold,
    PlusJakartaSans_400Regular,
    PlusJakartaSans_500Medium,
    PlusJakartaSans_600SemiBold,
    PlusJakartaSans_700Bold,
  });

  useEffect(() => {
    if (fontsLoaded || fontError) SplashScreen.hideAsync();
  }, [fontsLoaded, fontError]);

  if (!fontsLoaded && !fontError) return null;

  return (
    <AppStateProvider>
      <StatusBar style="dark" />
      <RootNavigator />
    </AppStateProvider>
  );
}
