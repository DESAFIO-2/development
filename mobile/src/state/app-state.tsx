import * as Haptics from 'expo-haptics';
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { Platform, View } from 'react-native';
import Animated, { FadeInDown, FadeOutDown } from 'react-native-reanimated';

import { Icon } from '@/components/ui/icon';
import { Txt } from '@/components/ui/txt';
import { apagarFoto, apagarFotosDoUsuario, guardarFoto, uriDaFoto } from '@/services/fotos-receita';
import { cofre } from '@/services/sessao';
import { type Resultado, useAutenticacao, type Usuario } from '@/state/auth';
import type { CriterioTerritorial } from '@/utils/territorio';
import {
  type Consulta,
  dadosVazios,
  type DadosUsuario,
  normalizarDados,
  novoId,
  type PreferenciasUsuario,
  type Receita,
  type RegistroDose,
  type Remedio,
} from '@/state/dados';
import { shadow } from '@/theme/shadows';
import {
  cancelarAdiamentoDose,
  cancelarAlarmesDiarios,
  deveCancelarAlarmesQuandoDescarregado,
  dispararAlertaDose,
  sincronizarAlarmesDiarios,
} from '@/utils/alarms';
import { chaveDoDia, horaAgora } from '@/utils/datas';

const ADIAR_MIN = 15;

type AppState = {
  usuario: Usuario | null;
  /** Há sessão guardada no aparelho (dá para desbloquear com biometria). */
  sessaoSalva: boolean;
  sessaoVerificada: boolean;
  biometriaDisponivel: boolean;
  entrar: (cpf: string, senha: string) => Promise<Resultado>;
  cadastrar: (
    dados: Partial<Usuario> & { cpf: string },
    senha: string,
    preferenciasIniciais?: PreferenciasUsuario,
  ) => Promise<Resultado>;
  desbloquearComBiometria: () => Promise<Resultado>;
  atualizarConsentimentoConta: (opcoes: { aceito: boolean; escopoIaExterna: boolean }) => Promise<Resultado>;
  atualizarTerritorio: (dados: {
    cep: string;
    regiaoAdministrativa: string;
    ubsReferencia: string;
    ubsCnes?: string;
    ubsEndereco?: string;
    subarea?: string;
    criterioTerritorial?: CriterioTerritorial;
  }) => Promise<Resultado>;
  sair: () => Promise<void>;

  /** Dados do usuário já carregados do cofre (antes disso as telas mostram "carregando"). */
  carregado: boolean;
  remedios: Remedio[];
  receitas: Receita[];
  consultas: Consulta[];
  doses: Record<string, RegistroDose>;
  dados: DadosUsuario;
  lembretesAtivos: boolean;
  definirLembretesAtivos: (ativo: boolean) => void;
  adicionarRemedio: (r: Omit<Remedio, 'id'>) => void;
  removerRemedio: (id: string) => void;
  adicionarReceita: (r: Omit<Receita, 'id'>) => void;
  /** Guarda a foto tirada na pasta do usuário logado e devolve o nome para `Receita.foto`. */
  guardarFotoReceita: (uriTemporaria: string) => Promise<string>;
  /** Endereço para exibir a foto de uma receita, ou nulo se ela não existe mais. */
  uriFotoReceita: (nome: string) => string | null;
  removerReceita: (id: string) => void;
  adicionarConsulta: (c: Omit<Consulta, 'id'>) => void;
  removerConsulta: (id: string) => void;
  registrarDose: (medId: string, nome?: string) => void;
  adiarDose: (medId: string) => void;
  /** Apaga remédios, receitas, consultas e alarmes deste CPF no aparelho. */
  apagarMeusDados: () => Promise<void>;
  toast: (mensagem: string, icone?: string) => void;
};

const Ctx = createContext<AppState | null>(null);

function vibrar() {
  if (Platform.OS !== 'web') Haptics.notificationAsync(Haptics.NotificationFeedbackType.Success);
}

export function AppStateProvider({ children }: { children: React.ReactNode }) {
  const auth = useAutenticacao();
  const cpf = auth.usuario?.cpf ?? null;
  // Os dados em memória andam junto com o CPF dono deles: se o usuário logado muda,
  // nada da pessoa anterior aparece nem é gravado no cofre da nova.
  const [estado, setEstado] = useState<{ dono: string | null; dados: DadosUsuario }>(() => ({
    dono: null,
    dados: dadosVazios(),
  }));
  const carregado = cpf !== null && estado.dono === cpf;
  const dados = useMemo(() => (carregado ? estado.dados : dadosVazios()), [carregado, estado.dados]);
  const [toastMsg, setToastMsg] = useState<{ id: number; texto: string; icone: string } | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const toast = useCallback((texto: string, icone = 'check_circle') => {
    if (timer.current) clearTimeout(timer.current);
    setToastMsg({ id: Date.now(), texto, icone });
    timer.current = setTimeout(() => setToastMsg(null), 2800);
  }, []);

  // Usuário logado: carrega o cofre do CPF dele.
  useEffect(() => {
    if (!cpf) return;
    let ativo = true;
    cofre.ler<unknown>(cpf).then((bruto) => {
      if (ativo) setEstado({ dono: cpf, dados: normalizarDados(bruto) });
    });
    return () => {
      ativo = false;
    };
  }, [cpf]);

  /** Aplica a mudança nos dados do usuário logado e grava no cofre dele. */
  const alterar = useCallback(
    (f: (d: DadosUsuario) => DadosUsuario) => {
      setEstado((atual) => {
        // Ainda carregando ou de outro CPF: não mexe (evita gravar por cima do cofre).
        if (!cpf || atual.dono !== cpf) return atual;
        const d = atual.dados;
        const base = d.doses.dia === chaveDoDia() ? d : { ...d, doses: { dia: chaveDoDia(), registros: {} } };
        const novo = f(base);
        cofre.salvar(cpf, novo).catch((e) => console.warn('[dados] não foi possível salvar.', e));
        return { dono: cpf, dados: novo };
      });
    },
    [cpf],
  );

  // Alarmes diários acompanham a lista de remédios e a preferência ativa da conta.
  const lembretesAtivos = dados.preferencias.lembretesAtivos;
  const assinaturaRemedios = dados.remedios.map((r) => `${r.id}|${r.horario}|${r.nome}|${r.dose}`).join(';');
  useEffect(() => {
    if (!carregado) {
      if (deveCancelarAlarmesQuandoDescarregado(auth.sessaoVerificada, auth.sessaoSalva)) {
        cancelarAlarmesDiarios().catch(() => console.warn('[alarmes] limpeza pendente.'));
      }
      return;
    }
    sincronizarAlarmesDiarios(
      lembretesAtivos
        ? dados.remedios.map((r) => ({ id: r.id, nome: r.nome, dose: r.dose, horario: r.horario }))
        : [],
      { ativo: lembretesAtivos },
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [carregado, auth.sessaoVerificada, auth.sessaoSalva, assinaturaRemedios, lembretesAtivos]);

  const value = useMemo<AppState>(() => {
    const nomeDe = (id: string) => {
      const r = dados.remedios.find((x) => x.id === id);
      return r ? `${r.nome} ${r.dose}`.trim() : undefined;
    };
    return {
      ...auth,
      carregado,
      dados,
      lembretesAtivos,
      definirLembretesAtivos: (ativo) => {
        alterar((d) => ({ ...d, preferencias: { ...d.preferencias, lembretesAtivos: ativo } }));
        toast(
          ativo ? 'Lembretes de medicamentos ativados.' : 'Lembretes de medicamentos desativados.',
          ativo ? 'notifications_active' : 'notifications_off',
        );
      },
      remedios: dados.remedios,
      receitas: dados.receitas,
      consultas: dados.consultas,
      doses: dados.doses.registros,
      adicionarRemedio: (r) => alterar((d) => ({ ...d, remedios: [...d.remedios, { ...r, id: novoId('rem') }] })),
      removerRemedio: (id) => {
        alterar((d) => {
          const { [id]: _removida, ...registros } = d.doses.registros;
          return { ...d, remedios: d.remedios.filter((x) => x.id !== id), doses: { ...d.doses, registros } };
        });
        cancelarAdiamentoDose(id).catch(() => undefined);
      },
      adicionarReceita: (r) => alterar((d) => ({ ...d, receitas: [...d.receitas, { ...r, id: novoId('rec') }] })),
      guardarFotoReceita: async (uriTemporaria) => {
        if (!cpf) throw new Error('Sem usuário logado para guardar a foto.');
        return guardarFoto(cpf, uriTemporaria);
      },
      uriFotoReceita: (nome) => (cpf ? uriDaFoto(cpf, nome) : null),
      removerReceita: (id) => {
        const foto = dados.receitas.find((x) => x.id === id)?.foto;
        alterar((d) => ({ ...d, receitas: d.receitas.filter((x) => x.id !== id) }));
        // Várias receitas lidas da mesma foto apontam para o mesmo arquivo: só apaga
        // quando nenhuma outra receita usa mais a foto.
        if (cpf && foto && !dados.receitas.some((x) => x.id !== id && x.foto === foto)) {
          try {
            apagarFoto(cpf, foto);
          } catch (e) {
            console.warn('[fotos] não foi possível apagar a foto.', e);
          }
        }
      },
      adicionarConsulta: (c) => alterar((d) => ({ ...d, consultas: [...d.consultas, { ...c, id: novoId('con') }] })),
      removerConsulta: (id) => alterar((d) => ({ ...d, consultas: d.consultas.filter((x) => x.id !== id) })),
      registrarDose: (medId, nome) => {
        if (!dados.remedios.some((r) => r.id === medId)) return;
        alterar((d) => ({
          ...d,
          // Tomou: desconta uma unidade do estoque em casa, se ele foi informado.
          remedios: d.remedios.map((r) =>
            r.id === medId && r.estoque !== undefined ? { ...r, estoque: Math.max(0, r.estoque - 1) } : r,
          ),
          doses: { ...d.doses, registros: { ...d.doses.registros, [medId]: { estado: 'tomada', hora: horaAgora() } } },
        }));
        cancelarAdiamentoDose(medId).catch(() => undefined);
        vibrar();
        toast(`Dose de ${nome ?? nomeDe(medId) ?? 'remédio'} registrada.`);
      },
      adiarDose: (medId) => {
        const r = dados.remedios.find((x) => x.id === medId);
        if (!r) return;
        alterar((d) => ({
          ...d,
          doses: { ...d.doses, registros: { ...d.doses.registros, [medId]: { estado: 'adiada', hora: horaAgora() } } },
        }));
        if (!lembretesAtivos) {
          toast('Dose adiada na lista. Os lembretes estão desativados em Perfil.', 'notifications_off');
          return;
        }
        // Lembra de novo daqui a 15 min (o diário de amanhã continua agendado).
        dispararAlertaDose({ id: r.id, nome: r.nome, dose: r.dose, horario: r.horario }, ADIAR_MIN * 60);
        toast(`Lembrete adiado por ${ADIAR_MIN} minutos.`, 'snooze');
      },
      apagarMeusDados: async () => {
        if (!cpf) return;
        await cofre.apagar(cpf);
        apagarFotosDoUsuario(cpf);
        await cancelarAlarmesDiarios();
        setEstado({ dono: cpf, dados: dadosVazios() });
        toast('Seus dados foram apagados deste aparelho.', 'delete');
      },
      toast,
    };
  }, [auth, alterar, carregado, cpf, dados, lembretesAtivos, toast]);

  return (
    <Ctx.Provider value={value}>
      {children}
      {toastMsg && (
        <Animated.View
          key={toastMsg.id}
          entering={FadeInDown}
          exiting={FadeOutDown}
          pointerEvents="none"
          className="absolute inset-x-6 bottom-28 items-center">
          <View
            className="flex-row items-center gap-2 rounded-full bg-inverse-surface px-4 py-2.5"
            style={shadow.xl}>
            <Icon name={toastMsg.icone} size={18} color="secondary-fixed" />
            <Txt v="label-md" className="shrink text-inverse-on-surface">
              {toastMsg.texto}
            </Txt>
          </View>
        </Animated.View>
      )}
    </Ctx.Provider>
  );
}

export function useApp() {
  const ctx = useContext(Ctx);
  if (!ctx) throw new Error('useApp precisa estar dentro de <AppStateProvider>');
  return ctx;
}
