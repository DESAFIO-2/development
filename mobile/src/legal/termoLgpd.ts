import { VERSAO_TERMO_LGPD } from '@/services/api';

export { VERSAO_TERMO_LGPD };

export const DATA_VIGENCIA_TERMO_LGPD = '01/12/2026';

export type SecaoTermoLgpd = {
  id: string;
  titulo: string;
  corpo: string;
};

export const SECOES_TERMO_LGPD: SecaoTermoLgpd[] = [
  {
    id: 'local',
    titulo: '1. O que fica guardado neste aparelho',
    corpo:
      'Seu perfil (nome, CPF local, nascimento, celular, e-mail, Cartão SUS e UBS), remédios, receitas, consultas, doses do dia e preferências de lembretes ficam cifrados no próprio aparelho (Keychain no iOS e Keystore no Android; na versão web permanecem apenas em memória durante a sessão). Sair da conta encerra o acesso, mas mantém o cofre local dos remédios isolado por CPF até você usar “Apagar meus dados deste aparelho”.',
  },
  {
    id: 'servidor',
    titulo: '2. O que é gravado no servidor da RemedIA',
    corpo:
      'Para autenticar sua conta e auditar o consentimento LGPD (A05), o banco de dados do servidor armazena somente o resumo criptográfico (HMAC-SHA256) do CPF, o hash da senha (Argon2id), tokens rotativos de sessão e os metadados do termo aceito (versão, data/hora de aceite, escopo opcional de IA externa e eventual revogação). Seus remédios, receitas e consultas não são enviados para banco clínico remoto.',
  },
  {
    id: 'transito-api',
    titulo: '3. Processamento transitório na API oficial',
    corpo:
      'Quando você envia uma pergunta no chat da RemedIA ou consulta uma orientação, o texto trafega por HTTPS até a API oficial do projeto, passa por mascaramento de dados pessoais (PII) na borda e pelas verificações determinísticas com base nas normas públicas do SUS. Logs operacionais do servidor excluem query strings e dados pessoais identificáveis.',
  },
  {
    id: 'ia-externa',
    titulo: '4. Uso opcional de provedor externo de IA',
    corpo:
      `Por padrão, o servidor responde de forma determinística usando regras e trechos normativos locais do SUS. Provedores externos de inteligência artificial só podem receber contexto mascarado quando você autorizar explicitamente o escopo opcional de IA externa dentro da versão vigente (${VERSAO_TERMO_LGPD}) e enquanto essa autorização estiver ativa. Envios já realizados antes de uma revogação seguem o tratamento ocorrido naquela requisição; a revogação vale imediatamente para novos pedidos.`,
  },
  {
    id: 'limites-direitos',
    titulo: '5. Finalidade informativa e seus direitos (LGPD)',
    corpo:
      'A RemedIA apoia a organização da rotina e a consulta às regras do SUS, mas não substitui prescrição nem avaliação médica ou farmacêutica. Você pode consultar este termo, aceitar atualizações de versão, ligar ou desligar a IA externa opcional ou revogar seu consentimento a qualquer momento em Perfil, além de apagar seus dados locais deste aparelho.',
  },
];

export const RESUMO_PRIVACIDADE_CADASTRO =
  `Li e aceito os Termos de Uso e a Política de Privacidade (LGPD, versão ${VERSAO_TERMO_LGPD}): perfil e registros clínicos ficam cifrados neste aparelho (sem banco clínico remoto), o servidor guarda credenciais e consentimento pseudonimizados, e perguntas ao chat passam pela API oficial com mascaramento (IA externa só com sua autorização acima).`;

export const RESUMO_PRIVACIDADE_PERFIL =
  'Seus remédios, receitas e consultas ficam cifrados neste aparelho (sair da conta não apaga esse cofre local). Perguntas ao chat passam pela API oficial por HTTPS com mascaramento de dados pessoais; provedor externo de IA só atua quando autorizado no consentimento vigente.';
