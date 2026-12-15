import { useState } from 'react';
import { Linking, Pressable, View } from 'react-native';

import { Icon } from '@/components/ui/icon';
import { Button, Pill } from '@/components/ui/primitives';
import { Txt } from '@/components/ui/txt';
import type {
  CoberturaNormativaPayload,
  EstoqueTemporalPayload,
  GuidanceBlockDTO,
  NormasDocumentacaoPayload,
  RedeCredenciadaPfpbPayload,
  UnidadesTerritoriaisPayload,
} from '@/services/api';
import { shadow } from '@/theme/shadows';
import {
  formatarDataHoraPtBr,
  limparCitacaoEmRegra,
  ordenarBlocos,
  rotuloRotaCobertura,
  rotuloStatusEstoqueOwa,
} from '@/utils/blocos';
import { abrirRota } from '@/utils/maps';
import {
  type ContextoTerritorial,
  coordenadaVerificada,
  ehUbsDoUsuario,
  formatarCep,
  priorizarPorSubarea,
} from '@/utils/territorio';

export type GuidanceBlocksListProps = {
  blocos?: GuidanceBlockDTO[] | null;
  territorio?: ContextoTerritorial;
  onSelecionarApresentacao?: (apresentacao: string) => void;
  onAbrirFarmacias?: () => void;
};

function BlockShell({
  titulo,
  icon,
  epistemologia,
  children,
}: {
  titulo: string;
  icon: string;
  epistemologia: string;
  children: React.ReactNode;
}) {
  return (
    <View
      className="mt-2.5 gap-2.5 rounded-xl border border-outline-variant/40 bg-surface-container-low p-3"
      style={shadow.sm}>
      <View className="flex-row items-center justify-between gap-2">
        <View className="flex-1 flex-row items-center gap-1.5">
          <Icon name={icon} size={16} color="primary" />
          <Txt v="label-md" className="text-primary">
            {titulo}
          </Txt>
        </View>
        <Pill label={epistemologia} tone="neutral" />
      </View>
      {children}
    </View>
  );
}

function BlocoCobertura({
  payload,
  onSelecionarApresentacao,
}: {
  payload: CoberturaNormativaPayload;
  onSelecionarApresentacao?: (apresentacao: string) => void;
}) {
  return (
    <BlockShell titulo="Cobertura e Via de Acesso" icon="verified" epistemologia="LCWA">
      {payload.input_conflict && (
        <View className="gap-1 rounded-lg border border-error/30 bg-error-container/50 p-2.5">
          <View className="flex-row items-center gap-1.5">
            <Icon name="warning" size={16} color="error" />
            <Txt v="label-sm" className="text-on-error-container">
              Conflito detectado entre texto digitado e documento enviado
            </Txt>
          </View>
          {payload.conflict_warnings?.map((w, i) => (
            <Txt key={i} v="body-sm" className="text-on-error-container">
              • {w}
            </Txt>
          ))}
        </View>
      )}

      {payload.items.map((item, idx) => {
        const rota = rotuloRotaCobertura(item.route);
        const chips =
          item.disambiguation_candidates && item.disambiguation_candidates.length > 0
            ? item.disambiguation_candidates
            : item.standardized_presentations ?? [];

        return (
          <View
            key={`${item.canonical_item}-${idx}`}
            className="gap-1.5 rounded-lg bg-surface-container-lowest p-2.5">
            <Txt v="label-lg" className="text-primary">
              {item.canonical_item}
            </Txt>
            {!!item.presentation && (
              <Txt v="body-sm" className="text-on-surface-variant">
                Apresentação: {item.presentation}
              </Txt>
            )}
            <View className="flex-row flex-wrap gap-1.5">
              <Pill label={rota.label} tone={rota.tone} />
              {item.requires_lme && <Pill label="Exige LME" tone="warning" />}
              {item.pfpb_free && <Pill label="Gratuito no PFPB" tone="success" />}
              {item.input_conflict && <Pill label="Confirmar conflito" tone="danger" />}
            </View>
            {chips.length > 0 && (
              <View className="mt-1 gap-1">
                <Txt v="label-sm" className="text-on-surface-variant">
                  Toque para especificar a apresentação:
                </Txt>
                <View className="flex-row flex-wrap gap-1.5">
                  {chips.slice(0, 6).map((c) => (
                    <Pressable
                      key={c}
                      accessibilityRole="button"
                      onPress={() => onSelecionarApresentacao?.(c)}
                      className="rounded-full border border-primary/30 bg-primary-fixed/40 px-2.5 py-1 active:opacity-75">
                      <Txt v="label-sm" className="text-primary">
                        {c}
                      </Txt>
                    </Pressable>
                  ))}
                </View>
              </View>
            )}
          </View>
        );
      })}
    </BlockShell>
  );
}

function BlocoNormas({ payload }: { payload: NormasDocumentacaoPayload }) {
  const [marcados, setMarcados] = useState<Record<number, boolean>>({});
  const [regrasAbertas, setRegrasAbertas] = useState(false);

  function alternarItem(idx: number) {
    setMarcados((prev) => ({ ...prev, [idx]: !prev[idx] }));
  }

  return (
    <BlockShell titulo="Normas e Documentação" icon="fact_check" epistemologia="NORMATIVO">
      {payload.validade_dias != null && (
        <Pill label={`Validade da receita: ${payload.validade_dias} dias`} tone="info" />
      )}

      {payload.checklist_documentos.length > 0 && (
        <View className="gap-1.5">
          <Txt v="label-sm" className="text-on-surface-variant">
            Checklist do que levar:
          </Txt>
          {payload.checklist_documentos.map((doc, idx) => {
            const marcado = Boolean(marcados[idx]);
            return (
              <Pressable
                key={`${doc}-${idx}`}
                accessibilityRole="checkbox"
                accessibilityState={{ checked: marcado }}
                onPress={() => alternarItem(idx)}
                className="flex-row items-center gap-2 rounded-lg bg-surface-container-lowest px-2.5 py-2 active:opacity-80">
                <Icon
                  name={marcado ? 'check_box' : 'check_box_outline_blank'}
                  size={18}
                  color={marcado ? 'secondary' : 'on-surface-variant'}
                />
                <Txt
                  v="body-sm"
                  className={`flex-1 ${marcado ? 'text-on-surface-variant line-through' : 'text-on-surface'}`}>
                  {limparCitacaoEmRegra(doc)}
                </Txt>
              </Pressable>
            );
          })}
        </View>
      )}

      {payload.regras_resumidas.length > 0 && (
        <View className="gap-1.5">
          <Pressable
            accessibilityRole="button"
            accessibilityState={{ expanded: regrasAbertas }}
            onPress={() => setRegrasAbertas((v) => !v)}
            className="flex-row items-center justify-between rounded-lg bg-surface-container-lowest px-2.5 py-2 active:opacity-80">
            <Txt v="label-sm" className="text-primary">
              Regras resumidas ({payload.regras_resumidas.length})
            </Txt>
            <Icon
              name={regrasAbertas ? 'expand_less' : 'expand_more'}
              size={18}
              color="on-surface-variant"
            />
          </Pressable>
          {regrasAbertas && (
            <View className="gap-1 rounded-lg bg-surface-container-lowest p-2.5">
              {payload.regras_resumidas.map((regra, idx) => (
                <Txt key={idx} v="body-sm" className="text-on-surface-variant">
                  • {limparCitacaoEmRegra(regra)}
                </Txt>
              ))}
            </View>
          )}
        </View>
      )}
    </BlockShell>
  );
}

function BlocoEstoque({
  payload,
  onSelecionarApresentacao,
}: {
  payload: EstoqueTemporalPayload;
  onSelecionarApresentacao?: (apresentacao: string) => void;
}) {
  const statusInfo = rotuloStatusEstoqueOwa(payload.stock_status);
  const bloquearSaldos =
    payload.suppressed ||
    payload.suspended_by_conflict ||
    !statusInfo.exibirUnidades;

  const horaItem = formatarDataHoraPtBr(payload.item_updated_at_utc);
  const horaPainel = formatarDataHoraPtBr(payload.panel_updated_at_utc);
  const fonteEstoque = payload.source?.trim().toLowerCase();
  const tituloEstoque =
    fonteEstoque === 'ubs'
      ? 'Situação de Estoque UBS (REME-DF)'
      : fonteEstoque === 'ceaf'
        ? 'Situação de Estoque CEAF-DF'
        : `Situação de Estoque (${payload.source})`;

  return (
    <BlockShell titulo={tituloEstoque} icon="inventory_2" epistemologia="OWA">
      <View className="flex-row flex-wrap items-center justify-between gap-2">
        <Txt v="label-lg" className="text-primary">
          {payload.canonical_item}
        </Txt>
        <Pill label={statusInfo.badge} tone={statusInfo.tone} />
      </View>

      <View className="gap-0.5 rounded-lg bg-surface-container-lowest p-2.5">
        <Txt v="label-sm" className="text-on-surface-variant">
          Item: {horaItem ?? 'sem registro próprio na amostra'}
        </Txt>
        <Txt v="label-sm" className="text-on-surface-variant">
          Painel ({payload.source}): {horaPainel ?? 'sem horário declarado'}
        </Txt>
      </View>

      {payload.stale_warning && (
        <View className="flex-row items-start gap-1.5 rounded-lg border border-tertiary/30 bg-tertiary-fixed/40 p-2">
          <Icon name="schedule" size={16} color="tertiary" />
          <Txt v="body-sm" className="flex-1 text-on-surface">
            Registro com defasagem temporal. Confirme na unidade antes de se deslocar.
          </Txt>
        </View>
      )}

      {bloquearSaldos ? (
        <View className="gap-1 rounded-lg bg-surface-container-lowest p-2.5">
          <Txt v="body-sm" className="text-on-surface">
            {payload.notice?.trim() ||
              'A ausência de registro nesta consulta não confirma falta do medicamento na farmácia.'}
          </Txt>
        </View>
      ) : (
        <View className="gap-1.5">
          {payload.unidades_com_registro.map((u, idx) => {
            const horaU = formatarDataHoraPtBr(u.item_updated_at_utc);
            return (
              <View
                key={`${u.cnes ?? u.unidade}-${idx}`}
                className="gap-0.5 rounded-lg bg-surface-container-lowest p-2.5">
                <Txt v="label-md" className="text-primary">
                  {u.unidade}
                </Txt>
                <View className="flex-row flex-wrap items-center gap-2">
                  {!!u.ra && (
                    <Txt v="label-sm" className="text-on-surface-variant">
                      {u.ra}
                    </Txt>
                  )}
                  {u.quantidade != null && (
                    <Txt v="label-sm" className="text-secondary">
                      Saldo registrado: {u.quantidade}
                    </Txt>
                  )}
                  {!u.quantidade && !!u.situacao && (
                    <Txt v="label-sm" className="text-on-surface-variant">
                      {u.situacao}
                    </Txt>
                  )}
                  {!!horaU && (
                    <Txt v="label-sm" className="text-on-surface-variant">
                      • {horaU}
                    </Txt>
                  )}
                </View>
              </View>
            );
          })}
        </View>
      )}

      {payload.presentation_confirmation_required &&
        payload.standardized_presentations &&
        payload.standardized_presentations.length > 0 && (
          <View className="gap-1">
            <Txt v="label-sm" className="text-on-surface-variant">
              Confirme a concentração/forma exata:
            </Txt>
            <View className="flex-row flex-wrap gap-1.5">
              {payload.standardized_presentations.slice(0, 6).map((ap) => (
                <Pressable
                  key={ap}
                  accessibilityRole="button"
                  onPress={() => onSelecionarApresentacao?.(ap)}
                  className="rounded-full border border-primary/30 bg-primary-fixed/40 px-2.5 py-1 active:opacity-75">
                  <Txt v="label-sm" className="text-primary">
                    {ap}
                  </Txt>
                </Pressable>
              ))}
            </View>
          </View>
        )}
    </BlockShell>
  );
}

function BlocoPfpb({
  payload,
  onAbrirFarmacias,
}: {
  payload: RedeCredenciadaPfpbPayload;
  onAbrirFarmacias?: () => void;
}) {
  return (
    <BlockShell titulo="Rede Farmácia Popular (PFPB)" icon="local_pharmacy" epistemologia="PFPB">
      {!!payload.ra_consultada && (
        <Txt v="label-sm" className="text-on-surface-variant">
          Região consultada: {payload.ra_consultada}
        </Txt>
      )}
      {!!payload.notice && (
        <Txt v="body-sm" className="text-on-surface-variant">
          {payload.notice}
        </Txt>
      )}
      {!!payload.source_declared_updated_at && (
        <Txt v="label-sm" className="text-on-surface-variant">
          Base declarada pelo MS: {payload.source_declared_updated_at}
        </Txt>
      )}

      {payload.estabelecimentos.slice(0, 5).map((est) => {
        const verifCoord = coordenadaVerificada({ coord_verified: est.coord_verified ?? false });
        const tel = est.phone ? est.phone.replace(/[^\d+]/g, '') : '';
        return (
          <View
            key={est.establishment_id || est.name}
            className="gap-1.5 rounded-lg bg-surface-container-lowest p-2.5">
            <Txt v="label-lg" className="text-primary">
              {est.name}
            </Txt>
            <Txt v="body-sm" className="text-on-surface-variant">
              {est.address}
              {est.cep ? ` • CEP ${formatarCep(est.cep)}` : ''}
            </Txt>
            <View className="flex-row flex-wrap gap-1.5">
              <Pill label="Sem estoque em tempo real" tone="warning" />
              <Pill
                label={verifCoord ? 'Coordenada verificada' : 'Coordenada não verificada'}
                tone={verifCoord ? 'success' : 'neutral'}
              />
            </View>
            <View className="flex-row flex-wrap gap-2 pt-0.5">
              <Button
                label={verifCoord && est.google_maps_url ? 'Como chegar' : 'Buscar no mapa'}
                icon={verifCoord && est.google_maps_url ? 'directions' : 'search'}
                variant={verifCoord && est.google_maps_url ? 'primary' : 'surface'}
                size="sm"
                className="flex-1"
                onPress={() => {
                  if (verifCoord && est.google_maps_url) {
                    Linking.openURL(est.google_maps_url).catch(() => abrirRota(est.address));
                    return;
                  }
                  abrirRota(`${est.name}, ${est.address}`);
                }}
              />
              {!!tel && (
                <Button
                  label="Ligar"
                  icon="call"
                  variant="surface"
                  size="sm"
                  onPress={() => Linking.openURL(`tel:${tel}`)}
                />
              )}
            </View>
          </View>
        );
      })}

      {onAbrirFarmacias && (
        <Button
          label="Ver mais farmácias no guia"
          icon="store"
          variant="surface"
          size="sm"
          onPress={onAbrirFarmacias}
        />
      )}
    </BlockShell>
  );
}

function BlocoUnidadesSus({
  payload,
  territorio,
  onAbrirFarmacias,
}: {
  payload: UnidadesTerritoriaisPayload;
  territorio?: ContextoTerritorial;
  onAbrirFarmacias?: () => void;
}) {
  const ordenadas = priorizarPorSubarea(
    payload.unidades.map((u) => ({
      ...u,
      neighborhood_or_ra: payload.ra_consultada ?? '',
      latitude: null,
      longitude: null,
      google_maps_url: u.google_maps_url ?? '',
    })),
    undefined,
  );

  return (
    <BlockShell titulo="Unidades SUS-DF" icon="local_hospital" epistemologia="SUS-DF">
      {!!payload.ra_consultada && (
        <Txt v="label-sm" className="text-on-surface-variant">
          Região consultada: {payload.ra_consultada}
        </Txt>
      )}
      {!!payload.notice && (
        <Txt v="body-sm" className="text-on-surface-variant">
          {payload.notice}
        </Txt>
      )}

      {ordenadas.slice(0, 5).map((u) => {
        const suaUbs = territorio ? ehUbsDoUsuario(u, territorio) : false;
        const verifCoord = coordenadaVerificada(u);
        const tel = u.phone ? u.phone.replace(/[^\d+]/g, '') : '';
        return (
          <View
            key={u.cnes || u.name}
            className="gap-1.5 rounded-lg bg-surface-container-lowest p-2.5">
            <View className="flex-row flex-wrap gap-1.5">
              {suaUbs && <Pill label="Sua UBS" tone="primary" />}
              <Pill label="SUS-DF" tone="success" />
              <Pill
                label={verifCoord ? 'Coordenada verificada' : 'Coordenada não verificada'}
                tone={verifCoord ? 'success' : 'neutral'}
              />
            </View>
            <Txt v="label-lg" className="text-primary">
              {u.name}
            </Txt>
            <Txt v="body-sm" className="text-on-surface-variant">
              {u.address}
              {u.cep ? ` • CEP ${formatarCep(u.cep)}` : ''}
            </Txt>
            <View className="flex-row flex-wrap gap-2 pt-0.5">
              <Button
                label={verifCoord && u.google_maps_url ? 'Como chegar' : 'Buscar no mapa'}
                icon={verifCoord && u.google_maps_url ? 'directions' : 'search'}
                variant={verifCoord && u.google_maps_url ? 'primary' : 'surface'}
                size="sm"
                className="flex-1"
                onPress={() => {
                  if (verifCoord && u.google_maps_url) {
                    Linking.openURL(u.google_maps_url).catch(() => abrirRota(u.address));
                    return;
                  }
                  abrirRota(`${u.name}, ${u.address}`);
                }}
              />
              {!!tel && (
                <Button
                  label="Ligar"
                  icon="call"
                  variant="surface"
                  size="sm"
                  onPress={() => Linking.openURL(`tel:${tel}`)}
                />
              )}
            </View>
          </View>
        );
      })}

      {onAbrirFarmacias && (
        <Button
          label="Abrir Guia de Farmácias"
          icon="store"
          variant="surface"
          size="sm"
          onPress={onAbrirFarmacias}
        />
      )}
    </BlockShell>
  );
}

/**
 * Renderiza os 5 blocos estruturados de `AgentResponse.blocos` ordenados por `block_priority`.
 */
export function GuidanceBlocksList({
  blocos,
  territorio,
  onSelecionarApresentacao,
  onAbrirFarmacias,
}: GuidanceBlocksListProps) {
  const lista = ordenarBlocos(blocos).filter((b) => b.status !== 'SKIPPED');
  if (lista.length === 0) return null;

  return (
    <View className="gap-1">
      {lista.map((bloco) => {
        if (bloco.block_type === 'COBERTURA_NORMATIVA') {
          return (
            <BlocoCobertura
              key={bloco.block_id}
              payload={bloco.payload}
              onSelecionarApresentacao={onSelecionarApresentacao}
            />
          );
        }
        if (bloco.block_type === 'NORMAS_E_DOCUMENTACAO') {
          return <BlocoNormas key={bloco.block_id} payload={bloco.payload} />;
        }
        if (bloco.block_type === 'ESTOQUE_TEMPORAL') {
          return (
            <BlocoEstoque
              key={bloco.block_id}
              payload={bloco.payload}
              onSelecionarApresentacao={onSelecionarApresentacao}
            />
          );
        }
        if (bloco.block_type === 'REDE_CREDENCIADA_PFPB') {
          return (
            <BlocoPfpb
              key={bloco.block_id}
              payload={bloco.payload}
              onAbrirFarmacias={onAbrirFarmacias}
            />
          );
        }
        if (bloco.block_type === 'UNIDADES_TERRITORIAIS') {
          return (
            <BlocoUnidadesSus
              key={bloco.block_id}
              payload={bloco.payload}
              territorio={territorio}
              onAbrirFarmacias={onAbrirFarmacias}
            />
          );
        }
        return null;
      })}
    </View>
  );
}
