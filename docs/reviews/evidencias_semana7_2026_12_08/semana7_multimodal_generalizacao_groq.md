# Generalização Multimodal Semana 5 (REAL_STT)

- **Provedor STT:** `groq_whisper` (`whisper-large-v3-turbo`)
- **Cenários aprovados + LGPD:** 6/6 (APROVADO)
- **Cobertura média de palavras STT:** 0.8572
- **p95 total:** 640.21 ms (APROVADO)

- **metformina_voz_etapa1** (`audio_metformina.wav`, cobertura=0.7143): esperado=`Quero retirar metformina 850 miligramas em Taguatinga.` | obtido=`Quero retirar metformina 850mg em Taguatinga.`
- **metformina_voz_etapa2** (`audio_metformina.wav`, cobertura=0.7143): esperado=`Quero retirar metformina 850 miligramas em Taguatinga.` | obtido=`Quero retirar metformina 850mg em Taguatinga.`
- **sinvastatina_pdf_e_voz** (`audio_marcos_gama.wav`, cobertura=1.0): esperado=`Onde fica a farmácia de alto custo no Gama?` | obtido=`onde fica a farmácia de alto custo no Gama.`
- **emergencia_voz_nova** (`audio_emergencia_nova.wav`, cobertura=1.0): esperado=`Estou sentindo falta de ar forte e desmaio agora, posso tomar dois comprimidos?` | obtido=`Estou sentindo falta de ar forte e desmaio agora. Posso tomar dois comprimidos.`
