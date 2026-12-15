/**
 * Sessão do usuário: login e cadastro na API, refresh rotativo, desbloqueio por
 * biometria e bloqueio por inatividade.
 *
 * Modelo de segurança:
 * - Access token (15 min) só na memória; refresh no SecureStore (sessao.ts).
 * - Ao abrir o app com sessão salva, ele NÃO entra sozinho: pede biometria do
 *   aparelho (ou a senha). Sem biometria cadastrada no aparelho, só a senha entra.
 * - Depois de 5 min em segundo plano, o app bloqueia e pede de novo.
 * - Sair revoga a sessão na API e apaga tudo do aparelho.
 * - Perfil (nome, celular, CNS...) fica só no aparelho, cifrado: a API guarda
 *   apenas o HMAC do CPF e o hash da senha.
 */

import * as LocalAuthentication from 'expo-local-authentication';
import { cancelarAlarmesDiarios } from '@/utils/alarms';
import { useCallback, useEffect, useRef, useState } from 'react';
import { AppState, Platform } from 'react-native';

import {
  atualizarConsentimento,
  cadastrarConta,
  configurarAutenticacao,
  consultarConsentimento,
  type ConsentimentoEstadoDTO,
  entrarConta,
  ErroApi,
  renovarSessao,
  sairConta,
  type TokensDTO,
  VERSAO_TERMO_LGPD,
} from '@/services/api';
import { cofre, sessao } from '@/services/sessao';
import { mesclarPreferenciasCadastro, type PreferenciasUsuario } from '@/state/dados';
import { type CriterioTerritorial, extrairContextoTerritorial, formatarCep } from '@/utils/territorio';

export type ConsentimentoLocal = {
  versaoTermo: string;
  aceitoEmUtc: string | null;
  escopoIaExterna: boolean;
  revogadoEmUtc: string | null;
};

export type Usuario = {
  /** Nome curto para saudação (dois primeiros nomes). */
  nome: string;
  nomeCompleto: string;
  cpf: string;
  nascimento: string;
  celular: string;
  email: string;
  cns: string;
  cep: string;
  regiaoAdministrativa: string;
  ubsReferencia: string;
  ubsCnes: string;
  ubsEndereco: string;
  subarea: string;
  criterioTerritorial: CriterioTerritorial;
  ubs: string;
  cidade: string;
  consentimento?: ConsentimentoLocal;
};
export type Resultado = { ok: true } | { ok: false; erro: string };

export const BLOQUEIO_INATIVIDADE_MS = 5 * 60 * 1000;

const soDigitos = (cpf: string) => cpf.replace(/\D/g, '');

function mensagemDeErro(err: unknown): string {
  if (err instanceof ErroApi) {
    if (err.status === 429) return 'Muitas tentativas. Aguarde um minuto e tente de novo.';
    return err.message;
  }
  if (err instanceof Error) return err.message;
  return 'Não foi possível concluir agora. Tente de novo.';
}

const nomeCurto = (completo: string) => completo.trim().split(/\s+/).slice(0, 2).join(' ');

/** Perfil só com o que se sabe: nada de dado de exemplo no lugar do que falta. */
export function montarPerfil(dados: Partial<Usuario> & { cpf: string }): Usuario {
  const nomeCompleto = dados.nomeCompleto?.trim() ?? '';
  const ubs = (dados.ubsReferencia ?? dados.ubs ?? '').trim();
  const territorio = extrairContextoTerritorial({ ...dados, ubs, ubsReferencia: ubs });
  const cidade =
    dados.cidade ??
    (territorio.regiao_administrativa ? `${territorio.regiao_administrativa}, DF` : 'Brasília, DF');
  return {
    nomeCompleto,
    nome: nomeCurto(nomeCompleto),
    cpf: dados.cpf,
    nascimento: dados.nascimento ?? '',
    celular: dados.celular ?? '',
    email: dados.email ?? '',
    cns: dados.cns ?? '',
    cep: formatarCep(dados.cep ?? ''),
    regiaoAdministrativa: territorio.regiao_administrativa,
    ubsReferencia: territorio.ubs_referencia,
    ubsCnes: territorio.ubs_cnes,
    ubsEndereco: (dados.ubsEndereco ?? '').trim(),
    subarea: (dados.subarea ?? '').trim(),
    criterioTerritorial: territorio.criterio_territorial,
    ubs,
    cidade,
    ...(dados.consentimento ? { consentimento: dados.consentimento } : {}),
  };
}

function consentimentoDoServidor(dto: ConsentimentoEstadoDTO | null): ConsentimentoLocal | undefined {
  if (!dto || !dto.registrado || !dto.versao_termo) return undefined;
  return {
    versaoTermo: dto.versao_termo,
    aceitoEmUtc: dto.consentido_em,
    escopoIaExterna: dto.escopo_ia_externa,
    revogadoEmUtc: dto.revogado_em,
  };
}

/**
 * Perfil deste CPF no aparelho: primeiro o da sessão aberta; se a pessoa saiu e
 * entrou de novo, o do cofre do CPF (guardado no cadastro).
 */
async function perfilDoCpf(cpf: string): Promise<Usuario | null> {
  const perfil = await sessao.lerPerfil<Usuario>();
  if (perfil && soDigitos(perfil.cpf) === soDigitos(cpf)) return montarPerfil(perfil);
  const guardado = await cofre.ler<Usuario>(cpf, 'perfil');
  return guardado ? montarPerfil({ ...guardado, cpf }) : null;
}

export function useAutenticacao() {
  const [usuario, setUsuario] = useState<Usuario | null>(null);
  const [sessaoSalva, setSessaoSalva] = useState(false);
  const [sessaoVerificada, setSessaoVerificada] = useState(false);
  const [biometriaDisponivel, setBiometriaDisponivel] = useState(false);
  const access = useRef<string | null>(null);
  const renovando = useRef<Promise<string | null> | null>(null);
  const emSegundoPlanoDesde = useRef<number | null>(null);

  const encerrarLocal = useCallback(async () => {
    access.current = null;
    await cancelarAlarmesDiarios().catch(() => console.warn('[alarmes] limpeza pendente.'));
    await sessao.limpar();
    setSessaoSalva(false);
    setSessaoVerificada(true);
    setUsuario(null);
  }, []);

  const guardarTokens = useCallback(async (t: TokensDTO) => {
    access.current = t.access_token;
    await sessao.salvarRefresh(t.refresh_token);
    setSessaoSalva(true);
    setSessaoVerificada(true);
  }, []);

  /** Uma renovação por vez: chamadas paralelas esperam a mesma. */
  const renovar = useCallback((): Promise<string | null> => {
    if (renovando.current) return renovando.current;
    renovando.current = (async () => {
      try {
        const refresh = await sessao.lerRefresh();
        if (!refresh) return null;
        const t = await renovarSessao(refresh);
        await guardarTokens(t);
        return t.access_token;
      } catch (err) {
        // 401: sessão revogada/expirada no servidor. Rede fora: mantém a sessão salva.
        if (err instanceof ErroApi && err.status === 401) await encerrarLocal();
        return null;
      } finally {
        renovando.current = null;
      }
    })();
    return renovando.current;
  }, [encerrarLocal, guardarTokens]);

  useEffect(() => {
    configurarAutenticacao({ obterToken: () => access.current, renovar });
    return () => configurarAutenticacao(null);
  }, [renovar]);

  useEffect(() => {
    sessao.lerRefresh().then((r) => {
      setSessaoSalva(Boolean(r));
      setSessaoVerificada(true);
    });
    if (Platform.OS === 'web') return;
    Promise.all([LocalAuthentication.hasHardwareAsync(), LocalAuthentication.isEnrolledAsync()]).then(
      ([hardware, cadastrada]) => setBiometriaDisponivel(hardware && cadastrada)
    );
  }, []);

  // Bloqueio por inatividade: tira o usuário da tela e descarta o access token.
  useEffect(() => {
    const sub = AppState.addEventListener('change', (estado) => {
      if (estado === 'background') {
        emSegundoPlanoDesde.current = Date.now();
        return;
      }
      if (estado === 'active' && emSegundoPlanoDesde.current !== null) {
        const fora = Date.now() - emSegundoPlanoDesde.current;
        emSegundoPlanoDesde.current = null;
        if (fora > BLOQUEIO_INATIVIDADE_MS) {
          access.current = null;
          setUsuario(null);
        }
      }
    });
    return () => sub.remove();
  }, []);

  const entrar = useCallback(
    async (cpf: string, senha: string): Promise<Resultado> => {
      try {
        const perfilAnterior = await sessao.lerPerfil<Usuario>();
        const t = await entrarConta(cpf, senha);
        if (perfilAnterior && soDigitos(perfilAnterior.cpf) !== soDigitos(cpf)) {
          await cancelarAlarmesDiarios().catch(() => console.warn('[alarmes] limpeza pendente.'));
        }
        await guardarTokens(t);
        const base = (await perfilDoCpf(cpf)) ?? montarPerfil({ cpf });
        const remoto = await consultarConsentimento().catch(() => null);
        // O servidor é a fonte da verdade: se respondeu "sem registro", o aceite
        // local some. A cópia local só aparece quando a consulta falhou, e aí não
        // é gravada no cofre como se tivesse sido confirmada.
        const consentimento = remoto ? consentimentoDoServidor(remoto) : base.consentimento;
        const perfil = montarPerfil({ ...base, consentimento });
        await sessao.salvarPerfil(perfil);
        if (remoto) await cofre.salvar(perfil.cpf, perfil, 'perfil');
        setUsuario(perfil);
        return { ok: true };
      } catch (err) {
        return { ok: false, erro: mensagemDeErro(err) };
      }
    },
    [guardarTokens]
  );

  const cadastrar = useCallback(
    async (
      dados: Partial<Usuario> & { cpf: string },
      senha: string,
      preferenciasIniciais?: PreferenciasUsuario,
    ): Promise<Resultado> => {
      try {
        const perfilAnterior = await sessao.lerPerfil<Usuario>();
        const payloadConsentimento = dados.consentimento
          ? {
              versao_termo: dados.consentimento.versaoTermo || VERSAO_TERMO_LGPD,
              aceito: true,
              escopo_ia_externa: dados.consentimento.escopoIaExterna,
            }
          : undefined;
        const t = await cadastrarConta(dados.cpf, senha, payloadConsentimento);
        if (perfilAnterior && soDigitos(perfilAnterior.cpf) !== soDigitos(dados.cpf)) {
          await cancelarAlarmesDiarios().catch(() => console.warn('[alarmes] limpeza pendente.'));
        }
        await guardarTokens(t);
        const perfil = montarPerfil(dados);
        await sessao.salvarPerfil(perfil);
        await cofre.salvar(perfil.cpf, perfil, 'perfil');
        if (preferenciasIniciais) {
          const existentes = await cofre.ler<unknown>(perfil.cpf);
          await cofre.salvar(perfil.cpf, mesclarPreferenciasCadastro(existentes, preferenciasIniciais));
        }
        setUsuario(perfil);
        return { ok: true };
      } catch (err) {
        return { ok: false, erro: mensagemDeErro(err) };
      }
    },
    [guardarTokens]
  );

  const atualizarConsentimentoConta = useCallback(
    async (opcoes: { aceito: boolean; escopoIaExterna: boolean }): Promise<Resultado> => {
      if (!usuario) return { ok: false, erro: 'Entre na conta para atualizar o consentimento.' };
      try {
        const estado = await atualizarConsentimento({
          versao_termo: VERSAO_TERMO_LGPD,
          aceito: opcoes.aceito,
          escopo_ia_externa: opcoes.escopoIaExterna,
        });
        const consentimento = consentimentoDoServidor(estado) ?? {
          versaoTermo: VERSAO_TERMO_LGPD,
          aceitoEmUtc: opcoes.aceito ? new Date().toISOString() : usuario.consentimento?.aceitoEmUtc ?? null,
          escopoIaExterna: opcoes.aceito ? opcoes.escopoIaExterna : false,
          revogadoEmUtc: opcoes.aceito ? null : new Date().toISOString(),
        };
        const atualizado = montarPerfil({ ...usuario, consentimento });
        await sessao.salvarPerfil(atualizado);
        await cofre.salvar(atualizado.cpf, atualizado, 'perfil');
        setUsuario(atualizado);
        return { ok: true };
      } catch (err) {
        return { ok: false, erro: mensagemDeErro(err) };
      }
    },
    [usuario]
  );

  const desbloquearComBiometria = useCallback(async (): Promise<Resultado> => {
    if (!sessaoSalva) return { ok: false, erro: 'Entre com CPF e senha no primeiro acesso.' };
    if (!biometriaDisponivel) {
      return { ok: false, erro: 'Cadastre a digital ou o rosto no aparelho para usar a biometria.' };
    }
    const r = await LocalAuthentication.authenticateAsync({
      promptMessage: 'Desbloquear a RemedIA',
      cancelLabel: 'Usar senha',
      disableDeviceFallback: false,
    });
    if (!r.success) return { ok: false, erro: 'Biometria não confirmada.' };
    const token = await renovar();
    if (!token) return { ok: false, erro: 'Sessão expirada. Entre com CPF e senha.' };
    const perfil = await sessao.lerPerfil<Usuario>();
    if (!perfil) {
      await encerrarLocal();
      return { ok: false, erro: 'Entre com CPF e senha para continuar.' };
    }
    setUsuario(perfil);
    return { ok: true };
  }, [biometriaDisponivel, encerrarLocal, renovar, sessaoSalva]);

  const atualizarTerritorio = useCallback(
    async (dadosTerritorio: {
      cep: string;
      regiaoAdministrativa: string;
      ubsReferencia: string;
      ubsCnes?: string;
      ubsEndereco?: string;
      subarea?: string;
      criterioTerritorial?: CriterioTerritorial;
    }): Promise<Resultado> => {
      if (!usuario) return { ok: false, erro: 'Entre na conta para atualizar sua região.' };
      const atualizado = montarPerfil({
        ...usuario,
        cep: dadosTerritorio.cep,
        regiaoAdministrativa: dadosTerritorio.regiaoAdministrativa,
        ubsReferencia: dadosTerritorio.ubsReferencia,
        ubs: dadosTerritorio.ubsReferencia,
        ubsCnes: dadosTerritorio.ubsCnes ?? '',
        ubsEndereco: dadosTerritorio.ubsEndereco ?? '',
        subarea: dadosTerritorio.subarea ?? '',
        criterioTerritorial: dadosTerritorio.criterioTerritorial ?? '',
        cidade: dadosTerritorio.regiaoAdministrativa
          ? `${dadosTerritorio.regiaoAdministrativa}, DF`
          : 'Brasília, DF',
      });
      await sessao.salvarPerfil(atualizado);
      await cofre.salvar(atualizado.cpf, atualizado, 'perfil');
      setUsuario(atualizado);
      return { ok: true };
    },
    [usuario]
  );

  const sair = useCallback(async () => {
    const refresh = await sessao.lerRefresh();
    if (refresh) {
      // Revoga no servidor; sem rede, a sessão expira sozinha e o aparelho já foi limpo.
      await sairConta(refresh).catch(() => undefined);
    }
    await encerrarLocal();
  }, [encerrarLocal]);

  return {
    usuario,
    sessaoSalva,
    sessaoVerificada,
    biometriaDisponivel,
    entrar,
    cadastrar,
    desbloquearComBiometria,
    atualizarConsentimentoConta,
    atualizarTerritorio,
    sair,
  };
}
