import { router } from 'expo-router';
import { useState } from 'react';

import { FormScreen, Opcoes } from '@/components/layout/form-screen';
import { Button } from '@/components/ui/primitives';
import { maskDate, TextField } from '@/components/ui/text-field';
import { useApp } from '@/state/app-state';
import { type Consulta } from '@/state/dados';
import { diasAte, horarioValido, lerDataBR, maskHora } from '@/utils/datas';

const TIPOS: { id: Consulta['tipo']; label: string; icon: string }[] = [
  { id: 'consulta', label: 'Consulta', icon: 'stethoscope' },
  { id: 'exame', label: 'Exame', icon: 'biotech' },
];

export default function NovaConsulta() {
  const { usuario, adicionarConsulta, toast } = useApp();
  const [tipo, setTipo] = useState<Consulta['tipo']>('consulta');
  const [form, setForm] = useState({
    titulo: '',
    especialidade: '',
    data: '',
    hora: '',
    local: usuario?.ubs ?? '',
    observacao: '',
  });
  const [erros, setErros] = useState<Record<string, string>>({});

  const set = (campo: keyof typeof form) => (valor: string) => setForm((f) => ({ ...f, [campo]: valor }));
  const exame = tipo === 'exame';

  function salvar() {
    const e: Record<string, string> = {};
    const data = lerDataBR(form.data);
    if (form.titulo.trim().length < 2) e.titulo = exame ? 'Digite o nome do exame.' : 'Digite com quem é a consulta.';
    if (!data) e.data = 'Data inválida. Use DD/MM/AAAA.';
    else if (diasAte(data) < 0) e.data = 'Essa data já passou.';
    if (!horarioValido(form.hora)) e.hora = 'Use o formato HH:MM, por exemplo 14:30.';
    setErros(e);
    if (Object.keys(e).length) return;
    adicionarConsulta({
      tipo,
      titulo: form.titulo.trim(),
      especialidade: form.especialidade.trim(),
      data: form.data,
      hora: form.hora,
      local: form.local.trim(),
      observacao: form.observacao.trim(),
    });
    toast(`${exame ? 'Exame' : 'Consulta'} marcado na sua agenda.`, 'event_available');
    router.back();
  }

  return (
    <FormScreen title="Nova consulta ou exame" intro="Guarde aqui o que foi marcado na UBS. Avisamos na véspera.">
      <Opcoes label="O que é" opcoes={TIPOS} valor={tipo} onChange={setTipo} />
      <TextField
        label={exame ? 'Exame' : 'Profissional'}
        icon={exame ? 'biotech' : 'person'}
        placeholder={exame ? 'Ex.: Hemograma, glicemia em jejum' : 'Ex.: Dra. Ana, Clínico geral'}
        value={form.titulo}
        onChangeText={set('titulo')}
        error={erros.titulo}
      />
      <TextField
        label="Especialidade (opcional)"
        icon="medical_services"
        placeholder={exame ? 'Ex.: Coleta de sangue' : 'Ex.: Cardiologia'}
        value={form.especialidade}
        onChangeText={set('especialidade')}
      />
      <TextField
        label="Data"
        icon="event"
        placeholder="DD/MM/AAAA"
        keyboardType="number-pad"
        value={form.data}
        onChangeText={(t) => set('data')(maskDate(t))}
        error={erros.data}
      />
      <TextField
        label="Horário"
        icon="schedule"
        placeholder="HH:MM"
        keyboardType="number-pad"
        value={form.hora}
        onChangeText={(t) => set('hora')(maskHora(t))}
        error={erros.hora}
      />
      <TextField label="Local" icon="location_on" placeholder="Ex.: UBS 1 - Asa Sul, sala 4" value={form.local} onChangeText={set('local')} />
      <TextField
        label="Observação (opcional)"
        icon="sticky_note_2"
        placeholder={exame ? 'Ex.: jejum de 8 horas' : 'Ex.: levar os exames anteriores'}
        value={form.observacao}
        onChangeText={set('observacao')}
      />
      <Button label="Salvar na agenda" icon="check" iconColor="tertiary-fixed" size="lg" onPress={salvar} />
    </FormScreen>
  );
}
