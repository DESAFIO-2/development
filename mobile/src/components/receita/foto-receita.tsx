import { Image } from 'expo-image';
import * as ImagePicker from 'expo-image-picker';
import { useState } from 'react';
import { View } from 'react-native';

import { Icon } from '@/components/ui/icon';
import { Button } from '@/components/ui/primitives';
import { Txt } from '@/components/ui/txt';
import { fotosDisponiveis } from '@/services/fotos-receita';

// Foto legível na farmácia sem ocupar muito espaço; `exif: false` não devolve metadados.
const OPCOES: ImagePicker.ImagePickerOptions = { mediaTypes: ['images'], quality: 0.6, exif: false };

/**
 * Tira ou escolhe a foto da receita para guardar junto dela, só neste aparelho.
 * A foto não é lida nem enviada (ADR 0002): os dados continuam digitados abaixo.
 */
export function FotoReceita({ uri, onChange }: { uri: string | null; onChange: (uri: string | null) => void }) {
  const [erro, setErro] = useState<string | null>(null);
  if (!fotosDisponiveis) return null;

  async function tirarFoto() {
    setErro(null);
    const permissao = await ImagePicker.requestCameraPermissionsAsync();
    if (!permissao.granted) {
      setErro('Sem permissão para a câmera. Libere nos ajustes do celular ou escolha uma foto da galeria.');
      return;
    }
    const r = await ImagePicker.launchCameraAsync(OPCOES);
    if (!r.canceled && r.assets?.length) onChange(r.assets[0].uri);
  }

  async function escolherDaGaleria() {
    setErro(null);
    const r = await ImagePicker.launchImageLibraryAsync(OPCOES);
    if (!r.canceled && r.assets?.length) onChange(r.assets[0].uri);
  }

  return (
    <View className="gap-3 rounded-xl bg-surface-container p-3.5">
      <View className="flex-row items-start gap-2">
        <Icon name="photo_camera" size={22} color="primary" />
        <View className="flex-1 gap-0.5">
          <Txt v="label-lg" className="text-primary">
            Foto da receita (opcional)
          </Txt>
          <Txt v="body-sm" className="text-on-surface-variant">
            Para mostrar na farmácia. Fica só neste aparelho e não é lida: preencha os dados abaixo.
          </Txt>
        </View>
      </View>

      {uri ? (
        <View className="gap-2">
          <Image
            source={{ uri }}
            contentFit="contain"
            accessibilityLabel="Foto da receita"
            style={{ width: '100%', height: 220, borderRadius: 12 }}
          />
          <View className="flex-row gap-2">
            <Button label="Trocar" icon="photo_camera" variant="white" className="flex-1" onPress={tirarFoto} />
            <Button label="Remover" icon="delete_outline" iconColor="error" variant="white" className="flex-1" onPress={() => onChange(null)} />
          </View>
        </View>
      ) : (
        <View className="flex-row gap-2">
          <Button label="Tirar foto" icon="photo_camera" variant="white" className="flex-1" onPress={tirarFoto} />
          <Button label="Da galeria" icon="photo_library" variant="white" className="flex-1" onPress={escolherDaGaleria} />
        </View>
      )}

      {erro && (
        <Txt v="body-sm" className="text-error" accessibilityRole="alert">
          {erro}
        </Txt>
      )}
    </View>
  );
}
