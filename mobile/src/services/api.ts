/**
 * Cliente HTTP tipado do SUS Cidadão (Expo / React Native) conectado à API FastAPI oficial (`backend/`).
 *
 * Contratos espelhados estritamente de `backend/app/api/`:
 * - `GET  /health`
 * - `GET  /api/v1/medications/autocomplete`
 * - `POST /api/v1/prescriptions/audit`
 * - `POST /api/v1/agents/orchestrate`
 * - `POST /api/v1/agents/multimodal`
 * - `GET  /api/v1/pharmacies/nearby`
 * - `GET  /api/v1/locations/cep`
 * - `GET  /api/v1/ceaf-stock`
 */

import { Platform } from 'react-native';

export type CoverageRoute =
  | 'FARMACIA_POPULAR'
  | 'UBS_REME_DF'
  | 'FARMACIA_ALTO_CUSTO'
  | 'SISREG_EXAME_CONSULTA'
  | 'HOSPITALAR'
  | 'NAO_PADRONIZADO';

export interface HealthResponse {
  status: string;
  version: string;
  environment: string;
}

export interface AutocompleteMedicationItem {
  dcb_principio_ativo: string;
  concentracao: string;
  forma_farmaceutica: string;
  via_retirada: CoverageRoute;
  dispensacao_gratuita_prevista: boolean;
  exige_lme: boolean;
  texto_exibicao: string;
}

export interface AutocompleteResponse {
  consulta: string;
  total_encontrados: number;
  resultados: AutocompleteMedicationItem[];
}

export interface MedicationItemInput {
  nome_digitado: string;
  principio_ativo_dcb?: string | null;
  concentracao?: string | null;
  forma_farmaceutica?: string | null;
  posologia?: string | null;
  quantidade_prescrita?: string | null;
}

export interface PrescriptionAuditRequestDTO {
  itens: MedicationItemInput[];
  data_emissao?: string; // AAAA-MM-DD (hoje ou anterior)
  regiao_administrativa?: string;
  tipo_prescritor?: string;
  pergunta_adicional?: string | null;
}

export interface ItemRoteiroDTO {
  medicamento: string;
  principio_ativo_dcb: string;
  via_retirada: CoverageRoute;
  local_sugerido: string;
  o_que_levar: string[];
  dias_validade_receita: number | null;
  data_limite_validade: string | null;
  dias_restantes: number | null;
  alerta_vencimento_proximo: boolean;
  citacao_normativa: string;
}

export interface PrescriptionAuditResponseDTO {
  sucesso: boolean;
  regiao_administrativa: string;
  itens: ItemRoteiroDTO[];
  resumo_acolhedor: string;
  aviso_preservacao_ato_medico: string;
}

export interface AgentRequestDTO {
  itens?: MedicationItemInput[];
  data_emissao?: string; // AAAA-MM-DD
  regiao_administrativa?: string;
  tipo_prescritor?: string;
  pergunta_adicional?: string | null;
}

export interface ItemRoteiroCidadao {
  medicamento_ou_exame: string;
  principio_ativo_dcb: string;
  via_retirada: CoverageRoute;
  local_sugerido: string;
  o_que_levar: string[];
  dias_validade_receita: number | null;
  data_limite_validade: string | null;
  dias_restantes: number | null;
  alerta_vencimento_proximo: boolean;
  citacao_normativa: string;
}

export interface CitizenGuidanceCard {
  sucesso: boolean;
  regiao_administrativa: string;
  itens_auditados: ItemRoteiroCidadao[];
  resumo_acolhedor: string;
  aviso_preservacao_ato_medico: string;
  solicitou_automedicacao: boolean;
}

export interface RetrievalHitDTO {
  chunk_id: string;
  score: number;
  source_id: string;
  document_title: string;
  section: string;
  page_number: number;
  route_category: string;
  text: string;
  matched_dcb?: string | null;
  retriever_name: string;
  valid_from?: string | null;
  valid_to?: string | null;
  recorded_at?: string | null;
  superseded_by?: string | null;
}

export type StockStatusCode =
  | 'STOCK_FEED_UNAVAILABLE'
  | 'POSITIVE_SNAPSHOT_FRESH'
  | 'POSITIVE_SNAPSHOT_STALE'
  | 'EXPLICIT_ZERO_FRESH'
  | 'NOT_IN_PARTIAL_SNAPSHOT_OWA';

export type GuidanceBlockType =
  | 'COBERTURA_NORMATIVA'
  | 'NORMAS_E_DOCUMENTACAO'
  | 'ESTOQUE_TEMPORAL'
  | 'REDE_CREDENCIADA_PFPB'
  | 'UNIDADES_TERRITORIAIS';

export type GuidanceBlockEpistemology =
  | 'LCWA'
  | 'NORMATIVO'
  | 'OWA'
  | 'CATALOGO_PFPB'
  | 'CATALOGO_SUS_DF';

export type GuidanceBlockStatus = 'OK' | 'EMPTY' | 'UNAVAILABLE' | 'STALE' | 'SKIPPED';

export type ResolutionStatusContract =
  | 'RESOLVIDO_APRESENTACAO'
  | 'RESOLVIDO_PRINCIPIO_ATIVO_SEM_APRESENTACAO'
  | 'AMBIGUO_DESAMBIGUACAO'
  | 'NAO_RESOLVIDO';

export interface CoberturaItemDTO {
  canonical_item: string;
  dcb_name?: string | null;
  presentation?: string | null;
  resolution_status: ResolutionStatusContract;
  coverage_status: string;
  route?: string | null;
  requires_lme: boolean;
  pfpb_free: boolean;
  input_conflict: boolean;
  conflict_candidates?: string[];
  disambiguation_candidates?: string[];
  standardized_presentations?: string[];
}

export interface CoberturaNormativaPayload {
  items: CoberturaItemDTO[];
  source_ids: string[];
  input_conflict: boolean;
  conflict_warnings?: string[];
}

export interface BitemporalMetaDTO {
  chunk_id: string;
  valid_from?: string | null;
  valid_to?: string | null;
  recorded_at?: string | null;
  superseded_by?: string | null;
}

export interface NormasDocumentacaoPayload {
  checklist_documentos: string[];
  validade_dias?: number | null;
  regras_resumidas: string[];
  chunk_ids: string[];
  bitemporal_meta?: BitemporalMetaDTO[];
}

export interface UnidadeEstoqueRegistroDTO {
  unidade: string;
  cnes?: string | null;
  ra?: string | null;
  quantidade?: number | null;
  situacao?: string | null;
  item_updated_at_utc?: string | null;
}

export interface EstoqueTemporalPayload {
  canonical_item: string;
  source: string;
  stock_status: StockStatusCode;
  panel_updated_at_utc?: string | null;
  item_updated_at_utc?: string | null;
  age_hours?: number | null;
  stale_warning: boolean;
  suppressed: boolean;
  inferred_out_of_stock_prohibited: true;
  presentation_confirmation_required: boolean;
  standardized_presentations?: string[];
  suspended_by_conflict: boolean;
  notice?: string | null;
  unidades_com_registro: UnidadeEstoqueRegistroDTO[];
}

export interface EstabelecimentoPfpbDTO {
  establishment_id: string;
  name: string;
  address: string;
  ra_canonica?: string | null;
  phone?: string | null;
  cep?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  coord_verified?: boolean;
  google_maps_url?: string | null;
}

export interface RedeCredenciadaPfpbPayload {
  ra_consultada?: string | null;
  stock_realtime: false;
  coord_verified: boolean;
  source_declared_updated_at?: string | null;
  notice?: string | null;
  estabelecimentos: EstabelecimentoPfpbDTO[];
}

export interface UnidadeSusDfDTO {
  cnes: string;
  name: string;
  pharmacy_type: string;
  address: string;
  phone?: string | null;
  cep?: string | null;
  coord_verified: boolean;
  google_maps_url?: string | null;
}

export interface UnidadesTerritoriaisPayload {
  ra_consultada?: string | null;
  notice?: string | null;
  unidades: UnidadeSusDfDTO[];
}

export type GuidanceBlockDTO =
  | {
      block_id: string;
      block_priority: 1;
      block_type: 'COBERTURA_NORMATIVA';
      epistemology: 'LCWA';
      status: GuidanceBlockStatus;
      canonical_key: string;
      summary: string;
      payload: CoberturaNormativaPayload;
    }
  | {
      block_id: string;
      block_priority: 2;
      block_type: 'NORMAS_E_DOCUMENTACAO';
      epistemology: 'NORMATIVO';
      status: GuidanceBlockStatus;
      canonical_key: string;
      summary: string;
      payload: NormasDocumentacaoPayload;
    }
  | {
      block_id: string;
      block_priority: 3;
      block_type: 'ESTOQUE_TEMPORAL';
      epistemology: 'OWA';
      status: GuidanceBlockStatus;
      canonical_key: string;
      summary: string;
      payload: EstoqueTemporalPayload;
    }
  | {
      block_id: string;
      block_priority: 4;
      block_type: 'REDE_CREDENCIADA_PFPB';
      epistemology: 'CATALOGO_PFPB';
      status: GuidanceBlockStatus;
      canonical_key: string;
      summary: string;
      payload: RedeCredenciadaPfpbPayload;
    }
  | {
      block_id: string;
      block_priority: 5;
      block_type: 'UNIDADES_TERRITORIAIS';
      epistemology: 'CATALOGO_SUS_DF';
      status: GuidanceBlockStatus;
      canonical_key: string;
      summary: string;
      payload: UnidadesTerritoriaisPayload;
    };

export interface GenerationMetadata {
  status:
    | 'DETERMINISTICO'
    | 'GERADO'
    | 'FALHA_PROVEDOR'
    | 'SAIDA_REJEITADA'
    | 'CONTEXTO_REJEITADO'
    | 'ABSTENCAO'
    | 'BLOQUEADO';
  provider: string | null;
  model: string | null;
  latency_ms: number;
  error_code: string | null;
  fallback_used: boolean;
  prompt_version: string | null;
  context_chunk_ids: string[];
  context_truncated: boolean;
}

export interface AgentTrace {
  agent: string;
  elapsed_ms: number;
  status: string;
}

export interface AgentResponse {
  card: CitizenGuidanceCard;
  resposta_adicional: string | null;
  primary_route: string;
  evidencias: RetrievalHitDTO[];
  citacoes: string[];
  generation: GenerationMetadata;
  agent_trace: AgentTrace[];
  scientific_status: 'NAO_AVALIADO';
  blocos?: GuidanceBlockDTO[];
  input_conflict?: boolean;
  intents_detected?: string[];
}

export type CanalMultimodal = 'texto' | 'pdf' | 'voz';
export type StatusResolucaoItem =
  | 'EXATO_CATALOGO'
  | 'SUGESTAO_ORTOGRAFICA'
  | 'AMBIGUO_REQUER_CONFIRMACAO'
  | 'NAO_IDENTIFICADO';

export interface ExtractedFileReport {
  canal: 'pdf' | 'voz';
  aceito: boolean;
  motivos_rejeicao: string[];
  alertas: string[];
  paginas: number | null;
  duracao_segundos: number | null;
  caracteres_extraidos: number;
  pii_tipos_mascarados: string[];
  extrator_usado: string;
  latencia_ms: number;
}

export interface ExtractedCandidateItem {
  texto_origem: string;
  dcb_sugerido: string | null;
  concentracao_sugerida: string | null;
  forma_sugerida: string | null;
  origem_canal: CanalMultimodal;
  status_resolucao: StatusResolucaoItem;
  opcoes_autocomplete: string[];
}

export interface MultimodalResponse {
  sucesso: boolean;
  modalidades_recebidas: CanalMultimodal[];
  requer_confirmacao_usuario: boolean;
  candidatos_extraidos: ExtractedCandidateItem[];
  relatorios_entrada: ExtractedFileReport[];
  resultado_agentes: AgentResponse | null;
  motivo_falha_ou_bloqueio: string | null;
  mensagem_orientacao: string | null;
}

export interface NativeFileUpload {
  uri: string;
  name: string;
  type: string;
}

export interface MultimodalFormInput {
  pdfBlob?: Blob | null;
  pdfFile?: NativeFileUpload | null;
  audioBlob?: Blob | null;
  audioFile?: NativeFileUpload | null;
  itens?: MedicationItemInput[];
  pergunta_adicional?: string | null;
  regiao_administrativa?: string;
  data_emissao?: string; // AAAA-MM-DD
  tipo_prescritor?: string;
  confirmado_pelo_usuario?: boolean;
}

export type PharmacyNetwork = 'sus_df' | 'pfpb' | 'todas';
export type SusPharmacyCategory = 'todos' | 'ubs' | 'alto_custo';
export type NearbyScopeApplied = 'perimetro' | 'ra' | 'df';

export interface PharmacyLocationDTO {
  cnes: string;
  name: string;
  address: string;
  neighborhood_or_ra: string;
  pharmacy_type: string;
  latitude: number | null;
  longitude: number | null;
  google_maps_url: string;
  covered_ras?: string[] | null;
  distance_km?: number | null;
  ra_canonica?: string | null;
  subarea?: string | null;
  cep?: string | null;
  phone?: string | null;
  unit_category?: string | null;
  coord_verified?: boolean | null;
  establishment_id?: string | null;
  rede?: 'sus_df' | 'pfpb';
  coordinates_verified?: boolean | null;
  stock_realtime?: boolean | null;
  source_declared_updated_at?: string | null;
}

export interface NearbyPharmaciesResponseDTO {
  ra: string;
  total: number;
  update_schedule: string | null;
  rede?: PharmacyNetwork;
  tipo_sus?: SusPharmacyCategory;
  escopo_aplicado?: NearbyScopeApplied;
  raio_km_aplicado?: number | null;
  offset?: number;
  limite?: number;
  has_more?: boolean;
  next_offset?: number | null;
  items: PharmacyLocationDTO[];
}

export type CepCriterio = 'referencia_territorial' | 'cep_unidade' | 'sugestao_territorial';
export type CepFonte = 'ses_df' | 'brasilapi' | 'viacep' | 'cep_unidade' | 'faixa_cep';

export interface UbsSugeridaDTO {
  cnes: string;
  nome: string;
  endereco: string;
  ra_canonica: string;
  subarea: string | null;
}

export interface CepLookupResponseDTO {
  fonte: CepFonte;
  ra_canonica: string;
  subarea: string | null;
  criterio: CepCriterio;
  confirmacao_necessaria: boolean;
  unidades: UbsSugeridaDTO[];
}

export interface CeafStockItemDTO {
  cod_produto: string;
  desc_produto: string;
  unidade: string;
  disp_estoque: string;
  origem_abastecimento: string;
  psicotropico: string;
  ultima_atualizacao: string;
  updated_at: string | null;
  stale_warning: boolean;
}

export interface CeafStockResponseDTO {
  query: string;
  unidade: string;
  updated_at: string | null;
  synced_at_utc?: string | null;
  stale_warning: boolean;
  stale_after_hours: number;
  cobertura_escopo: 'CEAF_ALTO_CUSTO';
  cobertura_ubs_disponivel: boolean;
  aviso_cobertura: string;
  total: number;
  items: CeafStockItemDTO[];
}

export function getDefaultApiBaseUrl(): string {
  const envUrl = process.env.EXPO_PUBLIC_API_URL?.trim();
  if (envUrl) return envUrl.replace(/\/+$/, '');
  if (Platform.OS === 'web' && typeof window !== 'undefined') {
    const rawHost = window.location.hostname || '127.0.0.1';
    const host = rawHost === 'localhost' ? '127.0.0.1' : rawHost;
    return `http://${host}:8000`;
  }
  return 'http://127.0.0.1:8000';
}

/**
 * Fora do modo de desenvolvimento só fala HTTPS: senha, token e dado de saúde
 * nunca trafegam em texto puro. No `expo start` (__DEV__) o HTTP da rede local
 * continua liberado para testar no celular.
 */
export function exigirTransporteSeguro(url: string, emDesenvolvimento: boolean = __DEV__): void {
  if (!emDesenvolvimento && !url.toLowerCase().startsWith('https://')) {
    throw new Error('Conexão insegura bloqueada: a API precisa usar HTTPS.');
  }
}

function resolveUrl(path: string, baseUrl?: string): string {
  const cleanBase = (baseUrl?.trim() || getDefaultApiBaseUrl()).replace(/\/+$/, '');
  const cleanPath = path.startsWith('/') ? path : `/${path}`;
  const url = `${cleanBase}${cleanPath}`;
  exigirTransporteSeguro(url);
  return url;
}

// --- Autenticação ------------------------------------------------------------
// O app-state registra aqui como obter o access token (em memória) e como
// renová-lo. Assim toda chamada protegida leva o token sem cada tela saber dele.

type GanchosAuth = {
  obterToken: () => string | null;
  /** Renova a sessão; devolve o token novo ou null (sessão encerrada). */
  renovar: () => Promise<string | null>;
};

let ganchos: GanchosAuth | null = null;

export function configurarAutenticacao(g: GanchosAuth | null): void {
  ganchos = g;
}

export class ErroApi extends Error {
  constructor(
    message: string,
    readonly status: number
  ) {
    super(message);
    this.name = 'ErroApi';
  }
}

function extractErrorMessage(body: unknown, fallback: string): string {
  if (!body || typeof body !== 'object') return fallback;
  const detail = (body as { detail?: unknown }).detail;
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (Array.isArray(detail) && detail.length > 0) {
    const messages = detail
      .map((item) =>
        item && typeof item === 'object' && 'msg' in item ? String((item as { msg: unknown }).msg) : ''
      )
      .filter(Boolean);
    if (messages.length > 0) return messages.join('; ');
  }
  return fallback;
}

async function requestJson<T>(
  path: string,
  init?: RequestInit,
  baseUrl?: string,
  timeoutMs = 20000,
  { autenticar = true }: { autenticar?: boolean } = {}
): Promise<T> {
  const url = resolveUrl(path, baseUrl);
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const externalSignal = init?.signal;
  const onExternalAbort = () => controller.abort();
  if (externalSignal) {
    if (externalSignal.aborted) controller.abort();
    else externalSignal.addEventListener('abort', onExternalAbort, { once: true });
  }

  const enviar = (token: string | null) => {
    const headers = new Headers(init?.headers);
    if (token) headers.set('Authorization', `Bearer ${token}`);
    // credentials 'omit': a API não usa cookie; nada de sessão implícita.
    return fetch(url, { ...init, headers, credentials: 'omit', signal: controller.signal });
  };

  try {
    let res = await enviar(autenticar ? (ganchos?.obterToken() ?? null) : null);
    // Access token venceu: renova uma única vez e repete a chamada.
    if (res.status === 401 && autenticar && ganchos) {
      const novo = await ganchos.renovar();
      if (novo) res = await enviar(novo);
    }
    if (!res.ok) {
      let message = `Erro HTTP ${res.status}`;
      try {
        message = extractErrorMessage(await res.json(), message);
      } catch {
        // Ignora corpo não-JSON em erro HTTP.
      }
      throw new ErroApi(message, res.status);
    }
    if (res.status === 204) return undefined as T;
    return (await res.json()) as T;
  } catch (err) {
    const abortado =
      controller.signal.aborted ||
      (err instanceof Error &&
        (err.name === 'AbortError' ||
          /fetch request has been canceled|the operation was aborted/i.test(err.message)));
    if (abortado) {
      if (externalSignal?.aborted) {
        const abortErr = new Error('Requisição cancelada.');
        abortErr.name = 'AbortError';
        throw abortErr;
      }
      throw new Error(`Tempo esgotado ao aguardar o servidor (${url}).`);
    }
    if (err instanceof TypeError) {
      throw new Error(
        `API inacessível em ${url}. Inicie o backend com "make run-api" ou configure EXPO_PUBLIC_API_URL.`
      );
    }
    throw err;
  } finally {
    clearTimeout(timer);
    externalSignal?.removeEventListener('abort', onExternalAbort);
  }
}

export const VERSAO_TERMO_LGPD = '2026-12-01-v1';

export interface TokensDTO {
  access_token: string;
  refresh_token: string;
  token_type: 'bearer';
  expires_in: number;
}

export interface ConsentimentoEntradaDTO {
  versao_termo: string;
  aceito: boolean;
  escopo_ia_externa?: boolean;
}

export interface ConsentimentoEstadoDTO {
  versao_ativa: string;
  registrado: boolean;
  termo_vigente?: boolean;
  ativo: boolean;
  versao_termo: string | null;
  consentido_em: string | null;
  escopo_ia_externa: boolean;
  revogado_em: string | null;
}

const SEM_TOKEN = { autenticar: false };

function postJson(body: unknown): RequestInit {
  return {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  };
}

export function cadastrarConta(
  cpf: string,
  senha: string,
  consentimento?: ConsentimentoEntradaDTO,
  baseUrl?: string
): Promise<TokensDTO> {
  return requestJson<TokensDTO>(
    '/api/v1/auth/cadastro',
    postJson({ cpf, senha, ...(consentimento ? { consentimento } : {}) }),
    baseUrl,
    20000,
    SEM_TOKEN
  );
}

export function consultarConsentimento(baseUrl?: string): Promise<ConsentimentoEstadoDTO> {
  return requestJson<ConsentimentoEstadoDTO>('/api/v1/auth/consentimento', { method: 'GET' }, baseUrl, 15000);
}

export function atualizarConsentimento(
  payload: ConsentimentoEntradaDTO,
  baseUrl?: string
): Promise<ConsentimentoEstadoDTO> {
  return requestJson<ConsentimentoEstadoDTO>(
    '/api/v1/auth/consentimento',
    {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
    baseUrl,
    15000
  );
}

export function entrarConta(cpf: string, senha: string, baseUrl?: string): Promise<TokensDTO> {
  return requestJson<TokensDTO>('/api/v1/auth/login', postJson({ cpf, senha }), baseUrl, 20000, SEM_TOKEN);
}

export function renovarSessao(refresh_token: string, baseUrl?: string): Promise<TokensDTO> {
  return requestJson<TokensDTO>('/api/v1/auth/refresh', postJson({ refresh_token }), baseUrl, 15000, SEM_TOKEN);
}

export function sairConta(refresh_token: string, baseUrl?: string): Promise<void> {
  return requestJson<void>('/api/v1/auth/sair', postJson({ refresh_token }), baseUrl, 10000, SEM_TOKEN);
}

export async function checkHealth(baseUrl?: string): Promise<HealthResponse> {
  return requestJson<HealthResponse>('/health', { method: 'GET' }, baseUrl, 5000);
}

export async function autocompleteMedications(
  q: string,
  limite = 10,
  baseUrl?: string
): Promise<AutocompleteResponse> {
  const qs = new URLSearchParams({ q, limite: String(limite) });
  return requestJson<AutocompleteResponse>(
    `/api/v1/medications/autocomplete?${qs.toString()}`,
    { method: 'GET' },
    baseUrl
  );
}

export async function auditPrescription(
  payload: PrescriptionAuditRequestDTO,
  baseUrl?: string
): Promise<PrescriptionAuditResponseDTO> {
  return requestJson<PrescriptionAuditResponseDTO>(
    '/api/v1/prescriptions/audit',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
    baseUrl
  );
}

export async function orchestrateAgents(
  payload: AgentRequestDTO,
  baseUrl?: string
): Promise<AgentResponse> {
  return requestJson<AgentResponse>(
    '/api/v1/agents/orchestrate',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    },
    baseUrl,
    30000
  );
}

export async function orchestrateMultimodal(
  params: MultimodalFormInput,
  baseUrl?: string
): Promise<MultimodalResponse> {
  const form = new FormData();
  if (params.pdfBlob) {
    form.append('pdf_file', params.pdfBlob, 'receita.pdf');
  } else if (params.pdfFile) {
    form.append('pdf_file', params.pdfFile as unknown as Blob);
  }
  if (params.audioBlob) {
    form.append('audio_file', params.audioBlob, 'duvida.wav');
  } else if (params.audioFile) {
    form.append('audio_file', params.audioFile as unknown as Blob);
  }
  if (params.itens && params.itens.length > 0) {
    form.append('itens_json', JSON.stringify(params.itens));
  }
  if (params.pergunta_adicional?.trim()) {
    form.append('pergunta_adicional', params.pergunta_adicional.trim());
  }
  if (params.regiao_administrativa?.trim()) {
    form.append('regiao_administrativa', params.regiao_administrativa.trim());
  }
  if (params.data_emissao?.trim()) {
    form.append('data_emissao', params.data_emissao.trim());
  }
  if (params.tipo_prescritor?.trim()) {
    form.append('tipo_prescritor', params.tipo_prescritor.trim());
  }
  form.append('confirmado_pelo_usuario', params.confirmado_pelo_usuario ? 'true' : 'false');

  return requestJson<MultimodalResponse>(
    '/api/v1/agents/multimodal',
    {
      method: 'POST',
      body: form,
    },
    baseUrl,
    45000
  );
}

export async function lookupCep(cep: string, baseUrl?: string, signal?: AbortSignal): Promise<CepLookupResponseDTO> {
  const digitos = cep.replace(/\D/g, '');
  if (!/^\d{8}$/.test(digitos) || digitos === '00000000') {
    throw new ErroApi('CEP inválido. Informe oito dígitos.', 422);
  }
  const qs = new URLSearchParams({ cep: digitos });
  return requestJson<CepLookupResponseDTO>(
    `/api/v1/locations/cep?${qs.toString()}`,
    { method: 'GET', ...(signal ? { signal } : {}) },
    baseUrl,
    12000,
    SEM_TOKEN
  );
}

export async function fetchNearbyPharmacies(
  params: {
    ra?: string;
    q?: string;
    lat?: number;
    lng?: number;
    cep?: string;
    raio_km?: number;
    rede?: PharmacyNetwork;
    tipo_sus?: SusPharmacyCategory;
    offset?: number;
    limite?: number;
  },
  baseUrl?: string,
  signal?: AbortSignal
): Promise<NearbyPharmaciesResponseDTO> {
  const qs = new URLSearchParams();
  if (params.ra) qs.set('ra', params.ra);
  if (params.q) qs.set('q', params.q);
  if (params.lat !== undefined && params.lng !== undefined) {
    qs.set('lat', String(params.lat));
    qs.set('lng', String(params.lng));
  }
  if (params.cep) qs.set('cep', params.cep);
  if (params.raio_km !== undefined) qs.set('raio_km', String(params.raio_km));
  if (params.rede) qs.set('rede', params.rede);
  if (params.tipo_sus && params.tipo_sus !== 'todos') qs.set('tipo_sus', params.tipo_sus);
  if (params.offset !== undefined && params.offset > 0) qs.set('offset', String(params.offset));
  qs.set('limite', String(params.limite ?? 8));
  return requestJson<NearbyPharmaciesResponseDTO>(
    `/api/v1/pharmacies/nearby?${qs.toString()}`,
    { method: 'GET', ...(signal ? { signal } : {}) },
    baseUrl
  );
}

export async function fetchCeafStock(
  params: { q?: string; unidade?: string; limite?: number },
  baseUrl?: string
): Promise<CeafStockResponseDTO> {
  const qs = new URLSearchParams();
  if (params.q) qs.set('q', params.q);
  if (params.unidade) qs.set('unidade', params.unidade);
  qs.set('limite', String(params.limite ?? 15));
  return requestJson<CeafStockResponseDTO>(
    `/api/v1/ceaf-stock?${qs.toString()}`,
    { method: 'GET' },
    baseUrl
  );
}
