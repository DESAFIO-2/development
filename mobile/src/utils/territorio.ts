import type {
  CepCriterio,
  CepFonte,
  NearbyScopeApplied,
  PharmacyLocationDTO,
  PharmacyNetwork,
  SusPharmacyCategory,
} from '@/services/api';

export type CriterioTerritorial = CepCriterio | 'manual' | '';

export type ContextoTerritorial = {
  cep: string;
  regiao_administrativa: string;
  ubs_referencia: string;
  ubs_cnes: string;
  criterio_territorial: CriterioTerritorial;
};

export type UsuarioTerritorial = {
  cep?: string;
  regiaoAdministrativa?: string;
  ubs?: string;
  ubsReferencia?: string;
  ubsCnes?: string;
  criterioTerritorial?: CriterioTerritorial;
};

export const RAIOS_PERIMETRO_KM = [2, 5, 10] as const;
export type RaioPerimetroKm = (typeof RAIOS_PERIMETRO_KM)[number];

export const ORIENTACAO_UBS_REFERENCIA =
  'Cada cidadão tem uma Unidade Básica de Saúde de referência para atendimento e acompanhamento em saúde a partir do seu endereço residencial.\n\n' +
  'Atenção! Para os serviços de vacinação, farmácia básica e em situações de urgência o cidadão poderá buscar o atendimento em qualquer unidade, independente do endereço de moradia.';

export function limparCep(v: string): string {
  return v.replace(/\D/g, '').slice(0, 8);
}

export function formatarCep(v: string): string {
  const digitos = limparCep(v);
  return digitos.length > 5 ? `${digitos.slice(0, 5)}-${digitos.slice(5)}` : digitos;
}

export function cepValido(v: string): boolean {
  const digitos = limparCep(v);
  return /^\d{8}$/.test(digitos) && digitos !== '00000000';
}

/** Mesma faixa territorial do backend (`700 <= int(cep[:3]) <= 736` para o DF). */
export function cepPertenceAoDf(v: string): boolean {
  if (!cepValido(v)) return false;
  const prefixo = Number(limparCep(v).slice(0, 3));
  return prefixo >= 700 && prefixo <= 736;
}

/** Extrai a RA de rótulos legados do tipo "UBS 1 - Asa Sul" -> "Asa Sul". */
export function regiaoDaUbs(ubs: string): string {
  if (!ubs || !ubs.includes(' - ')) return '';
  return ubs.split(' - ').slice(1).join(' - ').trim();
}

export function extrairContextoTerritorial(usuario: UsuarioTerritorial | null | undefined): ContextoTerritorial {
  if (!usuario) {
    return { cep: '', regiao_administrativa: '', ubs_referencia: '', ubs_cnes: '', criterio_territorial: '' };
  }
  const ubsReferencia = (usuario.ubsReferencia ?? usuario.ubs ?? '').trim();
  const regiao = (usuario.regiaoAdministrativa ?? '').trim() || regiaoDaUbs(ubsReferencia);
  return {
    cep: formatarCep(usuario.cep ?? ''),
    regiao_administrativa: regiao,
    ubs_referencia: ubsReferencia,
    ubs_cnes: (usuario.ubsCnes ?? '').trim(),
    criterio_territorial: usuario.criterioTerritorial ?? '',
  };
}

/**
 * Distingue estritamente referência territorial SES-DF (`referencia_territorial`)
 * de coincidência cadastral de CEP (`cep_unidade`), sugestão (`sugestao_territorial`)
 * e preenchimento manual.
 */
export function descreverCriterioTerritorial(
  criterio: CriterioTerritorial,
  fonte?: CepFonte,
): { titulo: string; detalhe: string } {
  if (criterio === 'referencia_territorial') {
    return {
      titulo: 'UBS de referência confirmada pela SES-DF',
      detalhe: 'Identificada na área de adscrição territorial do GeoServer da SES-DF. Confirme antes de concluir.',
    };
  }
  if (criterio === 'cep_unidade') {
    return {
      titulo: 'CEP coincide com o da UBS cadastrada',
      detalhe: 'O CEP informado é o mesmo do endereço da unidade; confirme se ela atende a sua quadra residencial.',
    };
  }
  if (criterio === 'manual') {
    return {
      titulo: 'Informada manualmente',
      detalhe: 'Região e UBS preenchidas manualmente pelo cidadão.',
    };
  }
  const origem =
    fonte === 'ses_df'
      ? 'via GeoServer da SES-DF'
      : fonte === 'brasilapi'
        ? 'via BrasilAPI'
        : fonte === 'viacep'
          ? 'via ViaCEP'
          : 'por faixa de CEP do DF';
  return {
    titulo: 'Sugestão territorial para confirmação',
    detalhe: `Estimativa ${origem} com base na Região Administrativa. Confirme a UBS que atende seu endereço.`,
  };
}

export function coordenadaVerificada(item: {
  coord_verified?: boolean | null;
  coordinates_verified?: boolean | null;
}): boolean {
  return Boolean(item.coord_verified ?? item.coordinates_verified);
}

export function temEstoqueTempoReal(item: { stock_realtime?: boolean | null }): boolean {
  return item.stock_realtime === true;
}

export function ehUbsDoUsuario(
  item: { cnes?: string | null; name?: string | null },
  contexto: Pick<ContextoTerritorial, 'ubs_cnes' | 'ubs_referencia'>,
): boolean {
  const cnesItem = (item.cnes ?? '').trim();
  const cnesUsuario = contexto.ubs_cnes.trim();
  if (cnesItem && cnesUsuario) return cnesItem === cnesUsuario;
  const nomeItem = (item.name ?? '').trim().toLowerCase();
  const nomeUsuario = contexto.ubs_referencia.trim().toLowerCase();
  return Boolean(nomeItem && nomeUsuario && nomeItem === nomeUsuario);
}

function normalizarSemAcento(texto: string): string {
  return texto
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .trim();
}

export function priorizarPorSubarea(
  items: PharmacyLocationDTO[],
  subarea?: string | null,
): PharmacyLocationDTO[] {
  const alvo = normalizarSemAcento(subarea ?? '');
  if (!alvo) return items;
  const correspondentes: PharmacyLocationDTO[] = [];
  const restantes: PharmacyLocationDTO[] = [];
  for (const item of items) {
    const base = normalizarSemAcento(
      `${item.subarea ?? ''} ${item.neighborhood_or_ra ?? ''} ${item.address ?? ''}`,
    );
    if (base.includes(alvo)) correspondentes.push(item);
    else restantes.push(item);
  }
  return [...correspondentes, ...restantes];
}

export type ModoBuscaFarmacia = '2' | '5' | '10' | 'ra' | 'df';
export type FiltroTipoFarmacia = 'todas' | 'ubs' | 'pfpb' | 'alto_custo';

export type ParamsBuscaFarmacias = {
  ra?: string;
  cep?: string;
  raio_km?: number;
  rede: PharmacyNetwork;
  tipo_sus?: SusPharmacyCategory;
  q?: string;
  offset?: number;
  limite: number;
};

export function resolverFiltroFarmacia(filtro: FiltroTipoFarmacia): {
  rede: PharmacyNetwork;
  tipo_sus?: SusPharmacyCategory;
} {
  if (filtro === 'ubs') return { rede: 'sus_df', tipo_sus: 'ubs' };
  if (filtro === 'alto_custo') return { rede: 'sus_df', tipo_sus: 'alto_custo' };
  if (filtro === 'pfpb') return { rede: 'pfpb' };
  return { rede: 'todas' };
}

/**
 * Monta os parâmetros de `GET /api/v1/pharmacies/nearby` garantindo:
 * - `2/5/10 km`: envia `cep` + `raio_km` (sem `ra`);
 * - `Toda a RA`: usa exclusivamente a RA resolvida do CEP digitado quando houver CEP
 *   (nunca mistura RA do perfil com CEP editado); só usa RA do perfil se CEP vazio;
 * - `Todo o DF`: omite `cep`, `ra` e `raio_km`.
 */
export function montarParamsBuscaFarmacias(opts: {
  modo: ModoBuscaFarmacia;
  cep: string;
  raResolvida?: string;
  raPerfil?: string;
  filtro?: FiltroTipoFarmacia;
  rede?: PharmacyNetwork;
  q?: string;
  offset?: number;
  limite?: number;
}): ParamsBuscaFarmacias | null {
  const cepDigitos = limparCep(opts.cep);
  const temCepDf = cepDigitos.length === 8 && cepPertenceAoDf(cepDigitos);
  const cepFormatado = formatarCep(cepDigitos);
  const qLimpo = opts.q?.trim() || undefined;
  const limite = opts.limite ?? 12;
  const offset = opts.offset && opts.offset > 0 ? opts.offset : undefined;
  const redeFiltro = opts.filtro
    ? resolverFiltroFarmacia(opts.filtro)
    : { rede: opts.rede ?? 'todas' };

  if (opts.modo === 'df') {
    return {
      ...redeFiltro,
      ...(qLimpo ? { q: qLimpo } : {}),
      ...(offset !== undefined ? { offset } : {}),
      limite,
    };
  }

  if (opts.modo === 'ra') {
    const raAlvo = cepDigitos.length > 0 ? (opts.raResolvida ?? '').trim() : (opts.raPerfil ?? '').trim();
    if (!raAlvo) return null;
    return {
      ra: raAlvo,
      ...(temCepDf ? { cep: cepFormatado } : {}),
      ...redeFiltro,
      ...(qLimpo ? { q: qLimpo } : {}),
      ...(offset !== undefined ? { offset } : {}),
      limite,
    };
  }

  if (!temCepDf) return null;
  return {
    cep: cepFormatado,
    raio_km: Number(opts.modo),
    ...redeFiltro,
    ...(qLimpo ? { q: qLimpo } : {}),
    ...(offset !== undefined ? { offset } : {}),
    limite,
  };
}

export function chaveFarmacia(item: Pick<PharmacyLocationDTO, 'rede' | 'establishment_id' | 'cnes' | 'name'>): string {
  const rede = item.rede ?? 'sus_df';
  const id = item.establishment_id?.trim() || item.cnes?.trim() || item.name.trim().toLowerCase();
  return `${rede}:${id}`;
}

export function mesclarFarmaciasSemDuplicatas(
  atuais: PharmacyLocationDTO[],
  novas: PharmacyLocationDTO[],
): PharmacyLocationDTO[] {
  const vistos = new Set(atuais.map(chaveFarmacia));
  const resultado = [...atuais];
  for (const item of novas) {
    const chave = chaveFarmacia(item);
    if (!vistos.has(chave)) {
      vistos.add(chave);
      resultado.push(item);
    }
  }
  return resultado;
}

export function descreverEscopoAplicado(opts: {
  escopoAplicado?: NearbyScopeApplied | null;
  raioAplicado?: number | null;
  ra?: string | null;
  modoSolicitado?: ModoBuscaFarmacia;
}): { titulo: string; alertaFallbackRa: boolean } {
  const modoPorRaio =
    opts.modoSolicitado === '2' || opts.modoSolicitado === '5' || opts.modoSolicitado === '10';
  if (opts.escopoAplicado === 'perimetro' && opts.raioAplicado != null) {
    return {
      titulo: `Mostrando até ${opts.raioAplicado} km${opts.ra ? ` • ${opts.ra}` : ''}`,
      alertaFallbackRa: false,
    };
  }
  if (opts.escopoAplicado === 'ra') {
    return {
      titulo: opts.ra ? `Escopo aplicado: toda a RA (${opts.ra})` : 'Escopo aplicado: toda a Região Administrativa',
      alertaFallbackRa: modoPorRaio,
    };
  }
  if (opts.escopoAplicado === 'df') {
    return {
      titulo: 'Mostrando farmácias de todo o Distrito Federal',
      alertaFallbackRa: false,
    };
  }
  return {
    titulo: opts.ra ? `Região: ${opts.ra}` : 'Catálogo oficial SUS-DF e Farmácia Popular',
    alertaFallbackRa: false,
  };
}
