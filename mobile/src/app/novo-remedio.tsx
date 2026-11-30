import { router } from 'expo-router';
import { useEffect, useState } from 'react';
import { ActivityIndicator, Pressable, View } from 'react-native';

import { FormScreen, Interruptor } from '@/components/layout/form-screen';
import { Icon } from '@/components/ui/icon';
import { Button, Pill } from '@/components/ui/primitives';
import { TextField } from '@/components/ui/text-field';
import { Txt } from '@/components/ui/txt';
import { autocompleteMedications, type AutocompleteMedicationItem, type CoverageRoute } from '@/services/api';
import { useApp } from '@/state/app-state';
import { colors } from '@/theme/tokens';
import { horarioValido, maskHora } from '@/utils/datas';

const ONDE_RETIRAR: Record<CoverageRoute, string> = {
  FARMACIA_POPULAR: 'Farmácia Popular',
  UBS_REME_DF: 'Farmácia da UBS',
  FARMACIA_ALTO_CUSTO: 'Farmácia de Alto Custo',
  SISREG_EXAME_CONSULTA: 'Regulação (SISREG)',
  HOSPITALAR: 'Uso hospitalar',
  NAO_PADRONIZADO: 'Fora da lista do SUS',
};

/** "LOSARTANA POTÁSSICA" -> "Losartana Potássica". */
function capitalizar(texto: string) {
  return texto.toLowerCase().replace(/(^|\s)(\p{L})/gu, (_, espaco: string, letra: string) => espaco + letra.toUpperCase());
}

export default function NovoRemedio() {
  const { adicionarRemedio, toast } = useApp();
  const [form, setForm] = useState({ nome: '', dose: '', horario: '', instrucao: '', estoque: '' });
  const [prioridade, setPrioridade] = useState(false);
  const [erros, setErros] = useState<Record<string, string>>({});
  const [resultados, setResultados] = useState<AutocompleteMedicationItem[]>([]);
  const [buscando, setBuscando] = useState(false);
  const [escolhido, setEscolhido] = useState<AutocompleteMedicationItem | null>(null);

  const set = (campo: keyof typeof form) => (valor: string) => setForm((f) => ({ ...f, [campo]: valor }));

  const termo = form.nome.trim();
  const buscar = !escolhido && termo.length >= 3;
  const sugestoes = buscar ? resultados : [];

  // Sugestões do catálogo do SUS (API) a partir de 3 letras, com espera de 350 ms entre teclas.
  useEffect(() => {
    if (!buscar) return;
    let ativo = true;
    const t = setTimeout(async () => {
      setBuscando(true);
      try {
        const r = await autocompleteMedications(termo, 5);
        if (ativo) setResultados(r.resultados);
      } catch {
        // Sem rede ou API fora: segue sem sugestão; o nome digitado vale do mesmo jeito.
        if (ativo) setResultados([]);
      } finally {
        if (ativo) setBuscando(false);
      }
    }, 350);
    return () => {
      ativo = false;
      clearTimeout(t);
    };
  }, [termo, buscar]);

  function escolher(item: AutocompleteMedicationItem) {
    setEscolhido(item);
    setForm((f) => ({ ...f, nome: capitalizar(item.dcb_principio_ativo), dose: f.dose || item.concentracao }));
  }

  function salvar() {
    const e: Record<string, string> = {};
    if (form.nome.trim().length < 2) e.nome = 'Digite o nome do remédio.';
    if (!horarioValido(form.horario)) e.horario = 'Use o formato HH:MM, por exemplo 08:00.';
    const estoque = form.estoque.trim() ? Number(form.estoque) : undefined;
    if (estoque !== undefined && (!Number.isInteger(estoque) || estoque < 0 || estoque > 9999)) {
      e.estoque = 'Use um número inteiro, por exemplo 30.';
    }
    setErros(e);
    if (Object.keys(e).length) return;
    adicionarRemedio({
      nome: form.nome.trim(),
      dose: form.dose.trim(),
      horario: form.horario,
      instrucao: form.instrucao.trim(),
      prioridade,
      ...(estoque !== undefined ? { estoque } : {}),
    });
    toast(`${form.nome.trim()} cadastrado. O alarme toca todo dia às ${form.horario}.`, 'alarm_on');
    router.back();
  }

  return (
    <FormScreen title="Novo remédio" intro="Cadastre um remédio que você toma. A RemedIA avisa todo dia no horário.">
      <View className="gap-2">
        <TextField
          label="Nome do remédio"
          icon="medication"
          placeholder="Ex.: Losartana"
          autoCapitalize="words"
          value={form.nome}
          onChangeText={(t) => {
            setEscolhido(null);
            set('nome')(t);
          }}
          error={erros.nome}
          hint="Digite 3 letras para ver sugestões da lista do SUS."
        />
        {buscar && buscando && <ActivityIndicator color={colors.primary} />}
        {sugestoes.map((s) => (
          <Pressable
            key={s.texto_exibicao}
            accessibilityRole="button"
            onPress={() => escolher(s)}
            className="flex-row items-center gap-3 rounded-xl bg-surface-container-lowest p-3 active:bg-surface-container-low">
            <Icon name="pill" size={20} color="secondary" />
            <View className="flex-1">
              <Txt v="label-lg" className="text-primary">
                {s.texto_exibicao}
              </Txt>
              <Txt v="body-sm" className="text-on-surface-variant">
                {ONDE_RETIRAR[s.via_retirada]}
                {s.dispensacao_gratuita_prevista ? ' • gratuito' : ''}
                {s.exige_lme ? ' • exige LME' : ''}
              </Txt>
            </View>
            <Icon name="add_circle" size={20} />
          </Pressable>
        ))}
        {escolhido && (
          <View className="flex-row flex-wrap gap-1.5">
            <Pill label={ONDE_RETIRAR[escolhido.via_retirada]} tone="info" />
            {escolhido.dispensacao_gratuita_prevista && <Pill label="Gratuito pelo SUS" tone="success" />}
          </View>
        )}
      </View>

      <TextField label="Dose" icon="straighten" placeholder="Ex.: 50 mg, 1 comprimido, 18 UI" value={form.dose} onChangeText={set('dose')} />
      <TextField
        label="Horário"
        icon="schedule"
        placeholder="HH:MM"
        keyboardType="number-pad"
        value={form.horario}
        onChangeText={(t) => set('horario')(maskHora(t))}
        error={erros.horario}
        hint="Se toma mais de uma vez por dia, cadastre um horário de cada vez."
      />
      <TextField
        label="Como tomar (opcional)"
        icon="info"
        placeholder="Ex.: em jejum, depois do almoço"
        value={form.instrucao}
        onChangeText={set('instrucao')}
      />
      <TextField
        label="Quantos tem em casa (opcional)"
        icon="inventory_2"
        placeholder="Ex.: 30"
        keyboardType="number-pad"
        value={form.estoque}
        onChangeText={(t) => set('estoque')(t.replace(/\D/g, '').slice(0, 4))}
        error={erros.estoque}
        hint="A cada dose registrada, desconta um. Avisamos quando estiver acabando."
      />
      <Interruptor
        icon="priority_high"
        titulo="Alta prioridade"
        texto="Ex.: insulina, remédio de pressão. Fica em destaque."
        value={prioridade}
        onChange={setPrioridade}
      />
      <View className="flex-row items-start gap-2 rounded-xl bg-surface-container p-3">
        <Icon name="shield_with_heart" size={18} color="secondary" />
        <Txt v="body-sm" className="flex-1 text-on-surface-variant">
          Cadastre como o médico receitou. A RemedIA não muda dose nem horário.
        </Txt>
      </View>
      <Button label="Salvar remédio" icon="check" iconColor="tertiary-fixed" size="lg" onPress={salvar} />
    </FormScreen>
  );
}
