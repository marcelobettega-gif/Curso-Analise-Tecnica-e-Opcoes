# Transcrições do curso no GitHub

O workflow abre o TubeTranscript no Chromium, envia os 55 links de `links.txt` em sequência e baixa os TXT que o site disponibilizar. Cada execução usa o conteúdo de `links.txt` na branch selecionada.

## Instalar e executar

1. Extraia o pacote na raiz do repositório. Inclua a pasta `.github` ao fazer o commit para a branch padrão.
2. Abra **Actions → Transcrever lista no TubeTranscript → Run workflow**.
3. Depois da execução, abra a pasta `transcricoes/` na branch que rodou o workflow. O próprio GitHub fornece o token de escrita usado pelo workflow.

## Arquivos gerados

| Arquivo | Conteúdo |
| --- | --- |
| `transcricoes/individuais/001_hb1__h9hjBo.txt` | Exemplo de nome de TXT individual, com posição e ID do vídeo |
| `transcricoes/transcricoes_compiladas.txt` | Uma seção por vídeo na ordem da lista, com os pendentes sinalizados |
| `transcricoes/pendencias.txt` | Progresso, links pendentes e motivo da pausa, quando houver |

Ao clicar em **Run workflow** novamente, a execução reaproveita os TXT válidos já presentes na branch. Os erros de um vídeo ficam registrados e o lote segue para o próximo. Se o TubeTranscript pedir a extensão para liberar o texto completo ou bloquear o acesso, o workflow salva o que obteve e registra a pausa. A conclusão da lista depende de o site disponibilizar os TXT completos ao runner.

Se a branch rejeitar o push, os TXT gerados ficam disponíveis no artefato `transcricoes-tubetranscript` da execução em **Actions**.
