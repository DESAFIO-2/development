/**
 * Guarda da sessão no aparelho.
 *
 * - Refresh token e perfil local vão para o expo-secure-store: Keychain no iOS e
 *   Keystore (AES) no Android, com acesso só com o aparelho desbloqueado e sem
 *   ir para backup/iCloud (WHEN_UNLOCKED_THIS_DEVICE_ONLY).
 * - O access token nunca é gravado: fica só na memória do app.
 * - Nada disso vai para AsyncStorage, localStorage ou log.
 * - Na web não existe armazenamento seguro equivalente: a sessão fica só em
 *   memória e some ao recarregar a página (de propósito).
 */

import * as SecureStore from 'expo-secure-store';
import { Platform } from 'react-native';

const CHAVE_REFRESH = 'remedia.refresh';
const CHAVE_PERFIL = 'remedia.perfil';

const OPCOES: SecureStore.SecureStoreOptions = {
  keychainAccessible: SecureStore.WHEN_UNLOCKED_THIS_DEVICE_ONLY,
};

const memoriaWeb = new Map<string, string>();
const seguro = Platform.OS !== 'web';

async function gravar(chave: string, valor: string): Promise<void> {
  if (seguro) await SecureStore.setItemAsync(chave, valor, OPCOES);
  else memoriaWeb.set(chave, valor);
}

async function ler(chave: string): Promise<string | null> {
  if (seguro) return SecureStore.getItemAsync(chave, OPCOES);
  return memoriaWeb.get(chave) ?? null;
}

async function apagar(chave: string): Promise<void> {
  if (seguro) await SecureStore.deleteItemAsync(chave, OPCOES);
  else memoriaWeb.delete(chave);
}

export const sessao = {
  salvarRefresh: (token: string) => gravar(CHAVE_REFRESH, token),
  lerRefresh: () => ler(CHAVE_REFRESH),

  async salvarPerfil<T>(perfil: T): Promise<void> {
    await gravar(CHAVE_PERFIL, JSON.stringify(perfil));
  },
  async lerPerfil<T>(): Promise<T | null> {
    const bruto = await ler(CHAVE_PERFIL);
    if (!bruto) return null;
    try {
      return JSON.parse(bruto) as T;
    } catch {
      await apagar(CHAVE_PERFIL);
      return null;
    }
  },

  /** Sair: apaga a sessão. O perfil local some junto (aparelho compartilhado). */
  async limpar(): Promise<void> {
    await Promise.all([apagar(CHAVE_REFRESH), apagar(CHAVE_PERFIL)]);
  },
};

/*
 * Dados do usuário (remédios, receitas, consultas, doses do dia) e perfil, um cofre por CPF.
 *
 * - Ficam no aparelho, cifrados no mesmo SecureStore da sessão. Não vão para a API.
 * - Sair NÃO apaga: o cofre só abre depois do login daquele CPF (senha ou biometria),
 *   e outra pessoa no mesmo aparelho cai em outro cofre. Para apagar de vez, há
 *   "Apagar meus dados deste aparelho" no perfil.
 * - O nome da chave usa um resumo do CPF, não o número (o SecureStore só aceita
 *   letras, números, ".", "-" e "_" no nome).
 * - O SecureStore pode recusar valores grandes (o iOS documenta 2048 bytes), então
 *   o JSON é gravado em pedaços de até 600 caracteres (no máximo 1800 bytes em UTF-8).
 */

const PEDACO = 600;

/** FNV-1a de 32 bits com duas sementes: 64 bits em hexadecimal. Só para nomear a chave. */
function resumo(texto: string): string {
  let a = 0x811c9dc5;
  let b = 0x01000193 ^ 0x5bd1e995;
  for (let i = 0; i < texto.length; i++) {
    const c = texto.charCodeAt(i);
    a = Math.imul(a ^ c, 0x01000193) >>> 0;
    b = Math.imul(b ^ c, 0x01000193) >>> 0;
  }
  return a.toString(16).padStart(8, '0') + b.toString(16).padStart(8, '0');
}

/** `espaco` separa cofres do mesmo CPF: "dados" (remédios etc.) e "perfil". */
/** Nome da pasta de fotos de receita do CPF: resumo, nunca o número (vai parar em caminho de arquivo). */
export function pastaFotosDoCpf(cpf: string): string {
  return `fotos-${resumo(`remedia:fotos:${cpf.replace(/\D/g, '')}`)}`;
}

function chaveDados(cpf: string, espaco: Espaco): string {
  return `remedia.${espaco}.${resumo(`remedia:${cpf.replace(/\D/g, '')}`)}`;
}

type Espaco = 'dados' | 'perfil';

/** Cabeçalho "geração:pedaços". Duas gerações (a/b) se alternam a cada gravação. */
async function lerCabecalho(base: string): Promise<{ geracao: 'a' | 'b'; total: number } | null> {
  const m = /^([ab]):(\d+)$/.exec((await ler(base)) ?? '');
  return m ? { geracao: m[1] as 'a' | 'b', total: Number(m[2]) } : null;
}

/** Uma gravação por vez: duas seguidas não se intercalam na mesma geração. */
let fila: Promise<void> = Promise.resolve();
function enfileirar<T>(tarefa: () => Promise<T>): Promise<T> {
  const proxima = fila.then(tarefa);
  fila = proxima.then(() => undefined, () => undefined);
  return proxima;
}

export const cofre = {
  /**
   * Grava a versão nova inteira na outra geração e só então troca o cabeçalho.
   * Se o app fechar no meio, o cabeçalho ainda aponta para a versão anterior, completa.
   */
  salvar(cpf: string, valor: unknown, espaco: Espaco = 'dados'): Promise<void> {
    return enfileirar(() => salvarAgora(cpf, valor, espaco));
  },

  ler<T>(cpf: string, espaco: Espaco = 'dados'): Promise<T | null> {
    return enfileirar(() => lerAgora<T>(cpf, espaco));
  },

  apagar(cpf: string, espaco: Espaco = 'dados'): Promise<void> {
    return enfileirar(() => apagarAgora(cpf, espaco));
  },
};

async function salvarAgora(cpf: string, valor: unknown, espaco: Espaco): Promise<void> {
  const base = chaveDados(cpf, espaco);
  const json = JSON.stringify(valor);
  const pedacos: string[] = [];
  for (let i = 0; i < json.length; i += PEDACO) pedacos.push(json.slice(i, i + PEDACO));
  const atual = await lerCabecalho(base);
  const nova = atual?.geracao === 'a' ? 'b' : 'a';
  await limparGeracao(base, nova);
  // Persistir antes dos pedaços permite apagar também uma escrita interrompida.
  await gravar(`${base}.${nova}.total`, String(pedacos.length));
  for (let i = 0; i < pedacos.length; i++) await gravar(`${base}.${nova}.${i}`, pedacos[i]);
  await gravar(base, `${nova}:${pedacos.length}`);
  if (atual) await limparGeracao(base, atual.geracao, atual.total);
}

async function lerAgora<T>(cpf: string, espaco: Espaco): Promise<T | null> {
  const base = chaveDados(cpf, espaco);
  const cab = await lerCabecalho(base);
  if (!cab) return null;
  let json = '';
  for (let i = 0; i < cab.total; i++) {
    const parte = await ler(`${base}.${cab.geracao}.${i}`);
    if (parte === null) return null;
    json += parte;
  }
  try {
    return JSON.parse(json) as T;
  } catch {
    return null;
  }
}

async function apagarAgora(cpf: string, espaco: Espaco): Promise<void> {
  const base = chaveDados(cpf, espaco);
  const cab = await lerCabecalho(base);
  // Preserve contagem legada antes de remover o ponteiro; falhas podem ser retomadas.
  if (cab) await gravar(`${base}.${cab.geracao}.total`, String(cab.total));
  await apagar(base);
  await limparGeracao(base, 'a');
  await limparGeracao(base, 'b');
}

async function limparGeracao(base: string, geracao: 'a' | 'b', conhecido = 0): Promise<void> {
  const meta = `${base}.${geracao}.total`;
  const gravado = Number(await ler(meta));
  let total = Number.isSafeInteger(gravado) && gravado >= 0 ? Math.max(gravado, conhecido) : conhecido;
  // Compatibilidade com versões sem metadado: escritas antigas eram sequenciais.
  if (total === 0) {
    while ((await ler(`${base}.${geracao}.${total}`)) !== null) total++;
  }
  if (total) await gravar(meta, String(total));
  for (let i = 0; i < total; i++) await apagar(`${base}.${geracao}.${i}`);
  await apagar(meta);
}
