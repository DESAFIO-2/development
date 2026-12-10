/**
 * Fotos de receita guardadas só neste aparelho, na pasta privada do app.
 *
 * A foto não é lida nem enviada a lugar nenhum (ADR 0002 proíbe OCR de receita): serve
 * só para a pessoa mostrar na farmácia. Cada CPF tem uma pasta própria, nomeada por um
 * resumo do CPF; "Apagar meus dados" apaga a pasta inteira.
 *
 * No navegador não há pasta privada do app, então a foto não é oferecida lá.
 */
import { Directory, File, Paths } from 'expo-file-system';
import { Platform } from 'react-native';

import { pastaFotosDoCpf } from '@/services/sessao';

const RAIZ = 'receitas-fotos';

export const fotosDisponiveis = Platform.OS !== 'web';

function pastaDoUsuario(cpf: string): Directory {
  return new Directory(Paths.document, RAIZ, pastaFotosDoCpf(cpf));
}

/** Só aceita o nome que nós mesmos geramos, para nenhum valor guardado apontar fora da pasta. */
function nomeValido(nome: string): boolean {
  return /^foto-[a-z0-9]+-[a-z0-9]+\.jpg$/.test(nome);
}

function novoNome(): string {
  return `foto-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}.jpg`;
}

/**
 * Copia a foto tirada (que o seletor deixa no cache) para a pasta do usuário e apaga a
 * cópia do cache. Devolve só o nome do arquivo: o caminho absoluto muda entre versões do app.
 */
export async function guardarFoto(cpf: string, uriTemporaria: string): Promise<string> {
  const pasta = pastaDoUsuario(cpf);
  pasta.create({ intermediates: true, idempotent: true });
  const nome = novoNome();
  const origem = new File(uriTemporaria);
  await origem.copy(new File(pasta, nome));
  descartarTemporaria(uriTemporaria);
  return nome;
}

/** Endereço para exibir a foto; nulo se o nome não é nosso ou o arquivo sumiu. */
export function uriDaFoto(cpf: string, nome: string): string | null {
  if (!fotosDisponiveis || !nomeValido(nome)) return null;
  const arquivo = new File(pastaDoUsuario(cpf), nome);
  return arquivo.exists ? arquivo.uri : null;
}

export function apagarFoto(cpf: string, nome: string): void {
  if (!fotosDisponiveis || !nomeValido(nome)) return;
  const arquivo = new File(pastaDoUsuario(cpf), nome);
  if (arquivo.exists) arquivo.delete();
}

export function apagarFotosDoUsuario(cpf: string): void {
  if (!fotosDisponiveis) return;
  const pasta = pastaDoUsuario(cpf);
  if (pasta.exists) pasta.delete();
}

/** Foto tirada e não guardada (a pessoa saiu da tela): não deixa sobra no cache. */
export function descartarTemporaria(uri: string): void {
  if (!fotosDisponiveis) return;
  try {
    const arquivo = new File(uri);
    if (arquivo.exists) arquivo.delete();
  } catch {
    // Cache do sistema: se não der para apagar agora, o sistema limpa depois.
  }
}
