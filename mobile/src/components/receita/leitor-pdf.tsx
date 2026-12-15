import * as DocumentPicker from 'expo-document-picker';
import { useState } from 'react';
import { ActivityIndicator, Platform, Pressable, View } from 'react-native';

import { Icon } from '@/components/ui/icon';
import { Button } from '@/components/ui/primitives';
import { Txt } from '@/components/ui/txt';
import { ErroApi, orchestrateMultimodal, type MultimodalFormInput } from '@/services/api';
import { useApp } from '@/state/app-state';
import { colors } from '@/theme/tokens';
import { extrairContextoTerritorial } from '@/utils/territorio';
import {
  interpretarLeitura,
  LIMITE_PDF_BYTES,
  mensagemErroEnvio,
  type OpcaoRemedio,
} from '@/utils/leitura-receita';

/** Monta o upload: no navegador o seletor entrega um File; no celular, uma URI local. */
function arquivoParaEnvio(asset: DocumentPicker.DocumentPickerAsset): MultimodalFormInput {
  if (Platform.OS === 'web' && asset.file) return { pdfBlob: asset.file };
  return { pdfFile: { uri: asset.uri, name: asset.name || 'receita.pdf', type: 'application/pdf' } };
}

/**
 * Lê uma receita digital em PDF e devolve os remédios encontrados para a pessoa marcar.
 * Não preenche nada sozinho: quem decide o que guardar é a pessoa.
 */
export function LeitorReceitaPdf({ onLeitura }: { onLeitura: (opcoes: OpcaoRemedio[]) => void }) {
  const { usuario } = useApp();
  const territorio = extrairContextoTerritorial(usuario);
  const [lendo, setLendo] = useState(false);
  const [aviso, setAviso] = useState<string | null>(null);
  const [arquivo, setArquivo] = useState<string | null>(null);

  async function escolherPdf() {
    const escolha = await DocumentPicker.getDocumentAsync({
      type: 'application/pdf',
      multiple: false,
      copyToCacheDirectory: true,
    });
    if (escolha.canceled || !escolha.assets?.length) return;
    const asset = escolha.assets[0];
    setArquivo(asset.name);
    onLeitura([]);

    if (asset.size && asset.size > LIMITE_PDF_BYTES) {
      setAviso(mensagemErroEnvio(413));
      return;
    }

    setLendo(true);
    setAviso(null);
    try {
      const resposta = await orchestrateMultimodal({
        ...arquivoParaEnvio(asset),
        ...(territorio.regiao_administrativa
          ? { regiao_administrativa: territorio.regiao_administrativa }
          : {}),
      });
      const leitura = interpretarLeitura(resposta);
      setAviso(leitura.aviso);
      onLeitura(leitura.opcoes);
    } catch (e) {
      setAviso(mensagemErroEnvio(e instanceof ErroApi ? e.status : null));
    } finally {
      setLendo(false);
    }
  }

  return (
    <View className="gap-3 rounded-xl bg-surface-container p-3.5">
      <View className="flex-row items-start gap-2">
        <Icon name="picture_as_pdf" size={22} color="primary" />
        <View className="flex-1 gap-0.5">
          <Txt v="label-lg" className="text-primary">
            Tem a receita digital em PDF?
          </Txt>
          <Txt v="body-sm" className="text-on-surface-variant">
            Lemos o PDF para achar os remédios. Seus dados pessoais são escondidos antes da leitura e o
            arquivo não fica guardado no servidor. Foto ou receita escaneada não funciona.
          </Txt>
        </View>
      </View>

      {lendo ? (
        <View className="flex-row items-center gap-2 py-2" accessibilityLiveRegion="polite">
          <ActivityIndicator color={colors.primary} />
          <Txt v="body-md" className="text-on-surface-variant">
            Lendo {arquivo ?? 'a receita'}…
          </Txt>
        </View>
      ) : (
        <Button
          label={arquivo ? 'Ler outro PDF' : 'Escolher PDF da receita'}
          icon="upload_file"
          variant="white"
          onPress={escolherPdf}
        />
      )}

      {aviso && !lendo && (
        <View
          className="flex-row items-start gap-2 rounded-xl bg-surface-container-lowest p-3"
          accessibilityRole="alert"
          accessibilityLiveRegion="polite">
          <Icon name="info" size={18} color="error" />
          <Txt v="body-sm" className="flex-1 text-on-surface">
            {aviso}
          </Txt>
        </View>
      )}
    </View>
  );
}

/** Lista de remédios encontrados, com caixa de marcar e o aviso de conferência de cada um. */
export function RemediosEncontrados({
  opcoes,
  marcados,
  onAlternar,
}: {
  opcoes: OpcaoRemedio[];
  marcados: ReadonlySet<string>;
  onAlternar: (rotulo: string) => void;
}) {
  if (!opcoes.length) return null;
  return (
    <View className="gap-2">
      <Txt v="label-md" upper className="text-on-surface-variant">
        Remédios da receita
      </Txt>
      <Txt v="body-sm" className="text-on-surface-variant">
        Marque os que quer guardar. Cada um vira uma receita com as datas abaixo.
      </Txt>
      {opcoes.map((o) => {
        const ativo = marcados.has(o.rotulo);
        return (
          <Pressable
            key={o.rotulo}
            accessibilityRole="checkbox"
            accessibilityState={{ checked: ativo }}
            onPress={() => onAlternar(o.rotulo)}
            className={`flex-row items-start gap-3 rounded-xl p-3 ${ativo ? 'bg-secondary-container' : 'bg-surface-container-lowest'}`}>
            <Icon name={ativo ? 'check_box' : 'check_box_outline_blank'} size={22} color={ativo ? 'secondary' : 'outline'} />
            <View className="flex-1 gap-0.5">
              <Txt v="label-lg" className="text-primary">
                {o.rotulo}
              </Txt>
              {o.aviso && (
                <Txt v="body-sm" className="text-on-surface-variant">
                  {o.aviso}
                </Txt>
              )}
            </View>
          </Pressable>
        );
      })}
    </View>
  );
}
