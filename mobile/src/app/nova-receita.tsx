import { router } from 'expo-router';
import { useEffect, useRef, useState } from 'react';
import { View } from 'react-native';

import { FormScreen, Opcoes } from '@/components/layout/form-screen';
import { FotoReceita } from '@/components/receita/foto-receita';
import { LeitorReceitaPdf, RemediosEncontrados } from '@/components/receita/leitor-pdf';
import { Icon } from '@/components/ui/icon';
import { Button } from '@/components/ui/primitives';
import { maskDate, TextField } from '@/components/ui/text-field';
import { Txt } from '@/components/ui/txt';
import { descartarTemporaria } from '@/services/fotos-receita';
import { useApp } from '@/state/app-state';
import { type TipoReceita } from '@/state/dados';
import { lerDataBR } from '@/utils/datas';
import { type OpcaoRemedio } from '@/utils/leitura-receita';

const TIPOS: { id: TipoReceita; label: string; dias: number }[] = [
  { id: 'Uso Contínuo', label: 'Uso contínuo', dias: 180 },
  { id: 'Simples', label: 'Simples', dias: 30 },
  { id: 'Controle Especial', label: 'Controle especial', dias: 30 },
];

/** Soma dias a "DD/MM/AAAA" e devolve no mesmo formato. */
function somarDias(texto: string, dias: number): string {
  const d = lerDataBR(texto);
  if (!d) return '';
  d.setDate(d.getDate() + dias);
  return `${String(d.getDate()).padStart(2, '0')}/${String(d.getMonth() + 1).padStart(2, '0')}/${d.getFullYear()}`;
}

export default function NovaReceita() {
  const { adicionarReceita, guardarFotoReceita, toast } = useApp();
  const [tipo, setTipo] = useState<TipoReceita>('Uso Contínuo');
  const [form, setForm] = useState({ medicamento: '', posologia: '', medico: '', crm: '', emitida: '', validade: '' });
  const [validadeEditada, setValidadeEditada] = useState(false);
  const [erros, setErros] = useState<Record<string, string>>({});
  // Remédios achados no PDF: os reconhecidos exatamente pelo catálogo já vêm marcados.
  const [lidos, setLidos] = useState<OpcaoRemedio[]>([]);
  const [marcados, setMarcados] = useState<Set<string>>(new Set());
  // Foto ainda no cache do seletor; só vai para a pasta do usuário ao salvar.
  const [foto, setFoto] = useState<string | null>(null);
  const [salvando, setSalvando] = useState(false);
  const fotoPendente = useRef<string | null>(null);

  function trocarFoto(uri: string | null) {
    if (fotoPendente.current && fotoPendente.current !== uri) descartarTemporaria(fotoPendente.current);
    fotoPendente.current = uri;
    setFoto(uri);
  }
  // Saiu sem salvar: a foto tirada não fica esquecida no cache.
  useEffect(
    () => () => {
      if (fotoPendente.current) descartarTemporaria(fotoPendente.current);
    },
    []
  );

  function receberLeitura(opcoes: OpcaoRemedio[]) {
    setLidos(opcoes);
    setMarcados(new Set(opcoes.filter((o) => o.sugerida).map((o) => o.rotulo)));
  }
  function alternar(rotulo: string) {
    setMarcados((atual) => {
      const novo = new Set(atual);
      if (novo.has(rotulo)) novo.delete(rotulo);
      else novo.add(rotulo);
      return novo;
    });
  }

  const set =(campo: keyof typeof form) => (valor: string) => setForm((f) => ({ ...f, [campo]: valor }));
  const diasDoTipo = (t: TipoReceita) => TIPOS.find((x) => x.id === t)?.dias ?? 30;

  // Sugere a validade pelo tipo, até a pessoa mexer nela.
  function mudarEmissao(t: string) {
    const emitida = maskDate(t);
    setForm((f) => ({ ...f, emitida, validade: validadeEditada ? f.validade : somarDias(emitida, diasDoTipo(tipo)) }));
  }
  function mudarTipo(t: TipoReceita) {
    setTipo(t);
    if (!validadeEditada) setForm((f) => ({ ...f, validade: somarDias(f.emitida, diasDoTipo(t)) }));
  }

  async function salvar() {
    if (salvando) return;
    const e: Record<string, string> = {};
    const emitida = lerDataBR(form.emitida);
    const validade = lerDataBR(form.validade);
    // Mantém a ordem em que os remédios aparecem na receita.
    const doPdf = lidos.map((o) => o.rotulo).filter((r) => marcados.has(r));
    const digitado = form.medicamento.trim();
    const medicamentos = [...doPdf, ...(digitado ? [digitado] : [])];
    if (digitado && digitado.length < 2) e.medicamento = 'Digite o remédio da receita.';
    else if (!medicamentos.length) {
      e.medicamento = lidos.length ? 'Marque um remédio acima ou digite aqui.' : 'Digite o remédio da receita.';
    }
    if (!emitida) e.emitida = 'Data inválida. Use DD/MM/AAAA.';
    if (!validade) e.validade = 'Data inválida. Use DD/MM/AAAA.';
    else if (emitida && validade < emitida) e.validade = 'A validade não pode ser antes da emissão.';
    setErros(e);
    if (Object.keys(e).length) return;

    let nomeFoto: string | undefined;
    if (foto) {
      setSalvando(true);
      try {
        nomeFoto = await guardarFotoReceita(foto);
        fotoPendente.current = null;
      } catch {
        setSalvando(false);
        toast('Não foi possível guardar a foto. Tente de novo ou salve sem ela.', 'error');
        return;
      }
    }

    for (const medicamento of medicamentos) {
      adicionarReceita({
        // Receitas lidas da mesma receita compartilham a foto (só se apaga com a última).
        ...(nomeFoto ? { foto: nomeFoto } : {}),
        medicamento,
        // "Como tomar" vale para um remédio só; com vários, cada um pode ser ajustado depois.
        posologia: medicamentos.length === 1 ? form.posologia.trim() : '',
        medico: form.medico.trim(),
        crm: form.crm.trim(),
        emitida: form.emitida,
        validade: form.validade,
        tipo,
      });
    }
    toast(
      medicamentos.length === 1
        ? 'Receita guardada. Avisamos quando estiver perto de vencer.'
        : `${medicamentos.length} receitas guardadas. Avisamos quando estiverem perto de vencer.`,
      'task_alt'
    );
    router.back();
  }

  const varios = lidos.length > 0;

  return (
    <FormScreen title="Nova receita" intro="Copie os dados da receita em papel ou digital. Ela fica guardada só neste aparelho.">
      <LeitorReceitaPdf onLeitura={receberLeitura} />
      <FotoReceita uri={foto} onChange={trocarFoto} />
      <RemediosEncontrados opcoes={lidos} marcados={marcados} onAlternar={alternar} />
      <TextField
        label={varios ? 'Outro remédio (opcional)' : 'Remédio'}
        icon="medication"
        placeholder="Ex.: Losartana Potássica 50 mg"
        value={form.medicamento}
        onChangeText={set('medicamento')}
        error={erros.medicamento}
        hint={varios ? 'Use se algum remédio da receita não apareceu na lista.' : undefined}
      />
      <TextField
        label={marcados.size + (form.medicamento.trim() ? 1 : 0) > 1 ? 'Como tomar (só com um remédio)' : 'Como tomar (opcional)'}
        icon="info"
        placeholder="Ex.: 1 comprimido pela manhã"
        value={form.posologia}
        onChangeText={set('posologia')}
      />
      <Opcoes label="Tipo de receita" opcoes={TIPOS} valor={tipo} onChange={mudarTipo} />
      <TextField
        label="Data de emissão"
        icon="event"
        placeholder="DD/MM/AAAA"
        keyboardType="number-pad"
        value={form.emitida}
        onChangeText={mudarEmissao}
        error={erros.emitida}
      />
      <TextField
        label="Válida até"
        icon="event_available"
        placeholder="DD/MM/AAAA"
        keyboardType="number-pad"
        value={form.validade}
        onChangeText={(t) => {
          setValidadeEditada(true);
          set('validade')(maskDate(t));
        }}
        error={erros.validade}
        hint="Preenchemos pelo tipo da receita. Se na receita estiver diferente, corrija aqui."
      />
      <TextField label="Médico (opcional)" icon="stethoscope" placeholder="Nome de quem receitou" value={form.medico} onChangeText={set('medico')} />
      <TextField label="CRM (opcional)" icon="badge" placeholder="Ex.: CRM-DF 12345" autoCapitalize="characters" value={form.crm} onChangeText={set('crm')} />
      <View className="flex-row items-start gap-2 rounded-xl bg-surface-container p-3">
        <Icon name="info" size={18} color="secondary" />
        <Txt v="body-sm" className="flex-1 text-on-surface-variant">
          Os prazos sugeridos são os mais comuns. Na dúvida, vale o que está escrito na receita ou o que a farmácia disser.
        </Txt>
      </View>
      <Button
        label={salvando ? 'Guardando…' : 'Salvar receita'}
        icon="check"
        iconColor="tertiary-fixed"
        size="lg"
        disabled={salvando}
        onPress={salvar}
      />
    </FormScreen>
  );
}
