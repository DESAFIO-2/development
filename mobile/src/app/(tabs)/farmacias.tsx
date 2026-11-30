import { useEffect, useState } from 'react';
import { ActivityIndicator, Linking, Pressable, TextInput, View } from 'react-native';

import { Screen } from '@/components/layout/screen';
import { Icon } from '@/components/ui/icon';
import { Vazio } from '@/components/layout/form-screen';
import { Button, Pill } from '@/components/ui/primitives';
import { Txt } from '@/components/ui/txt';
import { ErroApi, fetchNearbyPharmacies, type PharmacyLocationDTO } from '@/services/api';
import { useApp } from '@/state/app-state';
import { accentBorder, shadow } from '@/theme/shadows';
import { colors } from '@/theme/tokens';
import { abrirRota } from '@/utils/maps';

/** "UBS 1 - Asa Sul" -> "Asa Sul": a região que a API entende. */
function regiaoDaUbs(ubs: string): string {
  return ubs.split(' - ').slice(1).join(' - ').trim();
}

/** Encurta o tipo do cadastro oficial para caber na pílula. */
function tipoCurto(tipo: string): string {
  if (/alto custo|especializado/i.test(tipo)) return 'Alto Custo';
  if (/básica|ubs/i.test(tipo)) return 'Farmácia de UBS';
  if (/secundária/i.test(tipo)) return 'Atenção Secundária';
  return tipo;
}

const DOCUMENTOS = [
  { icon: 'assignment_turned_in', titulo: 'Receita médica válida (SUS ou particular)', texto: 'Emitida há no máximo 180 dias' },
  { icon: 'badge', titulo: 'Documento com foto e CPF (RG, CNH)', texto: 'Físico ou digital oficial' },
  { icon: 'credit_card', titulo: 'Cartão Nacional de Saúde (CNS)', texto: 'Disponível também no app SUS Digital' },
];

function FarmaciaCard({ f, destaque }: { f: PharmacyLocationDTO; destaque?: boolean }) {
  return (
    <View
      className="gap-3 overflow-hidden rounded-xl bg-surface-container-lowest p-4"
      style={[destaque ? shadow.lg : shadow.sm, accentBorder(destaque ? 0.3 : 0.22)]}>
      <View className="flex-row items-start justify-between gap-2">
        <View className="flex-1 gap-1">
          <Pill label={tipoCurto(f.pharmacy_type)} tone={/alto custo|especializado/i.test(f.pharmacy_type) ? 'gold' : 'success'} />
          <Txt v="title-md" w="bold" className="text-primary">
            {f.name}
          </Txt>
          <Txt v="body-sm" className="text-on-surface-variant" numberOfLines={2}>
            {f.address}
          </Txt>
        </View>
        {f.distance_km != null && (
          <Txt v="title-md" className="text-primary">
            {f.distance_km < 1 ? `${Math.round(f.distance_km * 1000)} m` : `${f.distance_km.toFixed(1)} km`}
          </Txt>
        )}
      </View>
      <Button
        label="Como chegar"
        icon="directions"
        onPress={() =>
          f.google_maps_url ? Linking.openURL(f.google_maps_url).catch(() => abrirRota(f.address)) : abrirRota(f.address)
        }
      />
    </View>
  );
}

type Escopo = 'regiao' | 'df';

export default function Farmacias() {
  const { usuario } = useApp();
  const regiao = regiaoDaUbs(usuario?.ubs ?? '');
  const [busca, setBusca] = useState('');
  const [escopo, setEscopo] = useState<Escopo>(regiao ? 'regiao' : 'df');
  const [lista, setLista] = useState<PharmacyLocationDTO[]>([]);
  const [atualizacao, setAtualizacao] = useState<string | null>(null);
  const [carregando, setCarregando] = useState(true);
  const [erro, setErro] = useState<string | null>(null);

  // Busca na API (cadastro oficial de farmácias do SUS-DF), com espera entre teclas.
  useEffect(() => {
    let ativo = true;
    const t = setTimeout(async () => {
      setCarregando(true);
      setErro(null);
      try {
        const r = await fetchNearbyPharmacies({
          ra: escopo === 'regiao' ? regiao : undefined,
          q: busca.trim() || undefined,
          limite: 15,
        });
        if (!ativo) return;
        setLista(r.items);
        setAtualizacao(r.update_schedule);
      } catch (e) {
        if (!ativo) return;
        setLista([]);
        setErro(e instanceof ErroApi && e.status === 429 ? 'Muitas buscas seguidas. Espere um minuto.' : 'Não foi possível buscar agora. Confira a internet e tente de novo.');
      } finally {
        if (ativo) setCarregando(false);
      }
    }, 350);
    return () => {
      ativo = false;
      clearTimeout(t);
    };
  }, [busca, escopo, regiao]);

  const ESCOPOS: { id: Escopo; label: string; icon: string }[] = [
    ...(regiao ? [{ id: 'regiao' as const, label: regiao, icon: 'location_on' }] : []),
    { id: 'df', label: 'Todo o DF', icon: 'map' },
  ];

  return (
    <Screen>
      {/* Título */}
      <View className="gap-2">
        <Pill label="Farmácias do SUS-DF" upper className="bg-surface-container-high" />
        <Txt v="headline-lg-mobile" className="text-primary">
          Onde retirar
        </Txt>
        <Txt v="body-sm" className="text-on-surface-variant">
          Farmácias das UBS e de Alto Custo do cadastro oficial da Secretaria de Saúde do DF.
        </Txt>
      </View>

      {/* Busca + região */}
      <View className="gap-2.5">
        <View className="h-14 flex-row items-center rounded-xl bg-surface-container-lowest pl-3.5 pr-2.5" style={shadow.sm}>
          <Icon name="search" size={20} color="on-tertiary-container" />
          <TextInput
            accessibilityLabel="Buscar farmácia"
            value={busca}
            onChangeText={setBusca}
            placeholder="Nome, bairro ou tipo de farmácia"
            placeholderTextColor={colors['on-surface-variant']}
            className="h-full flex-1 px-2.5 font-sans text-body-md text-primary"
          />
          {busca ? (
            <Pressable accessibilityRole="button" accessibilityLabel="Limpar busca" hitSlop={8} onPress={() => setBusca('')}>
              <Icon name="close" size={20} color="on-surface-variant" />
            </Pressable>
          ) : null}
        </View>
        <View className="flex-row gap-1 rounded-xl bg-surface-container-low p-1">
          {ESCOPOS.map((l) => {
            const ativo = l.id === escopo;
            return (
              <Pressable
                key={l.id}
                accessibilityRole="tab"
                accessibilityState={{ selected: ativo }}
                onPress={() => setEscopo(l.id)}
                className={`flex-1 flex-row items-center justify-center gap-1.5 rounded-lg px-2 py-2 ${ativo ? 'bg-surface-container-lowest' : ''}`}
                style={ativo ? shadow.sm : undefined}>
                <Icon name={l.icon} size={16} color={ativo ? 'secondary' : 'on-surface-variant'} />
                <Txt v="label-sm" className={ativo ? 'text-primary' : 'text-on-surface-variant'} numberOfLines={1}>
                  {l.label}
                </Txt>
              </Pressable>
            );
          })}
        </View>
      </View>

      {/* Lista */}
      <View className="gap-3.5">
        {carregando && <ActivityIndicator color={colors.primary} />}
        {!carregando && erro && <Vazio icon="cloud_off" titulo="Sem conexão com a RemedIA" texto={erro} />}
        {!carregando && !erro && lista.length === 0 && (
          <Vazio
            icon="store"
            titulo="Nenhuma farmácia encontrada"
            texto={escopo === 'regiao' ? 'Tente buscar em todo o DF.' : 'Tente outra palavra na busca.'}
          />
        )}
        {!carregando && lista.map((f, i) => <FarmaciaCard key={f.cnes || `${f.name}-${i}`} f={f} destaque={i === 0} />)}
        {!carregando && atualizacao && (
          <Txt v="label-sm" w="medium" className="text-center text-on-surface-variant">
            Atualização da fonte: {atualizacao}
          </Txt>
        )}
      </View>

      {/* O que levar */}
      <View className="gap-3 rounded-xl bg-surface-container-high p-4" style={[shadow.sm, accentBorder(0.3)]}>
        <View className="flex-row items-center gap-2">
          <View className="h-8 w-8 items-center justify-center rounded-lg bg-primary">
            <Icon name="badge" size={18} color="primary-fixed" />
          </View>
          <View className="flex-1">
            <Txt v="title-md" w="bold" className="text-primary">
              O que levar para retirar de graça
            </Txt>
            <Txt v="label-sm" w="medium" className="text-on-surface-variant">
              Documentos obrigatórios na farmácia
            </Txt>
          </View>
        </View>
        {DOCUMENTOS.map((d) => (
          <View key={d.titulo} className="flex-row items-center gap-2.5 rounded-lg bg-surface-container-lowest p-2.5">
            <Icon name={d.icon} size={20} color="secondary" />
            <View className="flex-1">
              <Txt v="label-lg" className="text-primary">
                {d.titulo}
              </Txt>
              <Txt v="body-sm" className="text-on-surface-variant">
                {d.texto}
              </Txt>
            </View>
          </View>
        ))}
      </View>

      {/* Disque Saúde */}
      <View
        className="flex-row items-center justify-between rounded-xl bg-primary p-4"
        style={[shadow.lg, { borderWidth: 1, borderColor: 'rgba(167, 200, 255, 0.35)' }]}>
        <View className="flex-1 flex-row items-center gap-3">
          <View className="h-10 w-10 items-center justify-center rounded-full bg-primary-container">
            <Icon name="support_agent" size={22} color="secondary-fixed" />
          </View>
          <View className="flex-1">
            <Txt v="title-md" w="bold" className="text-on-primary">
              Disque Saúde 136
            </Txt>
            <Txt v="body-sm" className="text-primary-fixed">
              Canal oficial SUS • 24h
            </Txt>
          </View>
        </View>
        <Button label="Ligar" icon="call" variant="success" size="sm" onPress={() => Linking.openURL('tel:136')} />
      </View>
    </Screen>
  );
}
