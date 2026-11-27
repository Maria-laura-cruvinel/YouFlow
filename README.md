# YouFlow AI

O YouFlow AI é um protótipo de apoio à expedição de pedidos em operações de comércio eletrônico com creators. Ele acompanha vendas por campanha, estima quantos pedidos ainda podem chegar e compara essa demanda com as vagas de expedição de cada produtor. Quando há risco de acúmulo, a equipe pode investigar a causa, simular capacidade adicional e aprovar uma intervenção.

O projeto foi desenvolvido para o Desafio de Inovação YouShop 2027. Dados, pessoas, produtos, previsões e resultados operacionais são sintéticos. A demonstração serve para avaliar o funcionamento do sistema e das suas decisões.

## Execute a demonstração

Use Python 3.11 ou superior. A imagem Docker usa Python 3.13. Execute os comandos na raiz do projeto.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

No Windows, abra dois terminais:

```powershell
# terminal 1 · backend
.\.venv\Scripts\python.exe -m operations_backend

# terminal 2 · interface
.\.venv\Scripts\python.exe -m streamlit run app.py
```

No Linux ou macOS, use `.venv/bin/python` no lugar de `.\.venv\Scripts\python.exe`. Abra [localhost:8501](http://localhost:8501) ou a URL informada pelo Streamlit.

Os artefatos da avaliação ficam em [data/models](data/models). Se precisar reproduzi-los, execute `python -m optimize_forecasting` no ambiente do projeto. Na ausência dos artefatos, o backend treina o Random Forest de contingência. Por padrão, os dois processos usam `data/youflow.sqlite3`. Para usar outro banco, defina `YOUFLOW_DB` com o mesmo caminho nos dois terminais. Use um backend por banco.

### Roteiro para a banca

1. Em **Simulador de campanhas → Replay operacional**, selecione **Demonstração YouFlow**. Confirme a campanha **CA01 · Lia Monteiro · Garrafa térmica Aurora** e clique em **Iniciar**.
2. Pause a rodada e avance hora a hora. Em **Visão geral** e **Previsões**, observe as vendas acumuladas, os novos pedidos previstos e a capacidade restante. O replay usa os eventos da CA01 enquanto acompanha os cinco produtores.
3. Na hora virtual **06**, abra **Alertas operacionais** e selecione o incidente do produtor **P01**. Com os artefatos entregues e sem intervenção prévia, a rodada reproduzida começa com risco normal e chega a risco alto, com **16 pedidos de possível acúmulo**.
4. Simule **uma vaga adicional por hora**. Nesse ponto da rodada, a projeção de acúmulo cai de **16 para 0**. A simulação se baseia na demanda e no horizonte daquele momento. Para aplicar a mudança no replay privado, registre o motivo, solicite a intervenção e clique em **Aprovar e aplicar**.
5. Confira a mudança de capacidade e o registro da ação na Central de Incidentes. Se o Groq estiver configurado e disponível, abra o diagnóstico armazenado ou solicite uma análise no alerta. O Copilot mostra as evidências, recomendações e um rascunho copiável para o produtor.

Para executar a demonstração local com aprovação, mantenha `YOUFLOW_PUBLIC=false`. A previsão, os alertas e a simulação funcionam também sem chave do Groq.

## O que a interface mostra

| Área | O que avaliar |
| --- | --- |
| **Visão geral** | Pedidos previstos, vendas, expedição, riscos por produtor e evolução ao longo da rodada. |
| **Creators, Produtores e Campanhas** | Indicadores filtráveis, nomes de creators e produtos, códigos do catálogo e séries observadas. |
| **Previsões** | Histórico de inferências por campanha, estimativa central e faixa P10–P90 quando há artefatos calibrados. |
| **Alertas operacionais** | Central de Incidentes com indicadores de gravidade, abas de ativos e histórico, fila selecionável, comparação Plotly entre demanda e capacidade, investigação e trilha de intervenções. |
| **YouFlow Copilot** | Conversas, resumo operacional, consumo da sessão, análises agrupadas pelo ID do incidente e versões dos diagnósticos. |
| **Simulador de campanhas** | Replay operacional compartilhado e cenário gerado isolado por sessão. O replay pode ser pausado, retomado ou avançado manualmente. |
| **Análise manual** | Consulta de previsões com valores informados pelo avaliador, sem avançar o replay. |

As velocidades **Normal**, **Rápida** e **Acelerada** usam, respectivamente, 10, 5 e 2 segundos por hora virtual. No replay, há cenários de operação normal, viralização, baixa conversão, campanhas simultâneas, redução de capacidade, intervenção preventiva e demonstração. A redução de capacidade reduz pela metade as vagas nas horas 6 a 15. A intervenção preventiva acrescenta três vagas por hora. No **Cenário gerado**, o avaliador escolhe perfis e gera eventos reprodutíveis para a sessão.

## Arquitetura e leitura do código

```mermaid
flowchart LR
    CSV["CSV sintéticos"] --> REPLAY["Replay e expedição"]
    MODELOS["Artefatos de previsão"] --> REPLAY
    REPLAY --> WORKER["Backend de operações"]
    WORKER --> DB[("SQLite")]
    DB --> UI["Streamlit"]
    UI -->|"comandos do avaliador"| DB
    DB -->|"comandos pendentes"| WORKER
    DB -->|"análises em fila"| COPILOT["Worker do Copilot"]
    COPILOT -->|"chamadas limitadas"| GROQ["Groq"]
    COPILOT -->|"diagnósticos e consumo"| DB
```

| Onde começar | Responsabilidade |
| --- | --- |
| [app.py](app.py) | Navegação e atualização dos painéis. Consulta o SQLite e envia comandos ao backend. |
| [operations_backend.py](operations_backend.py) e [operations_store.py](operations_store.py) | Executam o relógio, publicam o estado operacional, mantêm os alertas e aplicam comandos validados. |
| [src/simulation](src/simulation) e [simulation.py](simulation.py) | Carregam eventos, executam o replay, calculam o risco e geram o cenário isolado por sessão. |
| [forecasting_features.py](forecasting_features.py), [optimize_forecasting.py](optimize_forecasting.py) e [forecasting.py](forecasting.py) | Geram atributos, treinam e avaliam candidatos, carregam o modelo escolhido e estimam quantis. |
| [model.py](model.py) | Implementação original do Random Forest utilizada na contingência. |
| [operations_ui.py](operations_ui.py), [incidents_ui.py](incidents_ui.py) e [copilot_ui.py](copilot_ui.py) | Apresentam indicadores, incidentes, conversas, evidências e ações da interface. |
| [copilot.py](copilot.py), [copilot_store.py](copilot_store.py) e [groq_client.py](groq_client.py) | Montam o contexto, executam ferramentas permitidas, persistem análises e controlam requisições ao Groq. |
| [data/demo](data/demo), [data/models](data/models) e [tests](tests) | Separam os CSVs do replay, os artefatos do experimento e os testes automatizados. |

O backend avança mesmo com o navegador fechado. O Streamlit consulta o estado aproximadamente a cada dois segundos. Ao reiniciar o processo do backend, começa uma rodada nova e o histórico de alertas permanece no SQLite. A fila do Copilot executa as chamadas externas em segundo plano. Atualizações visuais leem os diagnósticos já armazenados.

## Da venda ao alerta

1. **Eventos e expedição.** A cada hora virtual, o replay lê os eventos dos CSVs de [data/demo](data/demo). Ele registra cliques e vendas por campanha, adiciona pedidos à fila e despacha até o limite de vagas daquela hora.
2. **Previsão.** Antes da campanha, o modelo usa dados históricos de alcance, CTR e conversão. Durante a campanha, usa os sinais disponíveis até a hora atual. O horizonte termina na hora virtual 24.
3. **Demanda e capacidade.** A demanda restante de um produtor soma **fila atual + previsão de pedidos futuros das campanhas + previsão de pedidos externos**. A projeção externa começa em zero e passa a usar o ritmo já observado. A capacidade restante soma as vagas planejadas para as horas futuras. Cada venda observada entra uma vez na fila.
4. **Classificação.** Com capacidade positiva, a razão demanda/capacidade define o risco. Abaixo de 80% é normal, de 80% a 100% é atenção, acima de 100% até 130% é alto e acima de 130% é crítico. Capacidade zero com demanda positiva é crítica. O possível acúmulo é `max(0, demanda - capacidade)`.
5. **Intervenção.** A interface consulta o efeito hipotético de novas vagas por hora. Se houver aprovação explícita, o backend atualiza apenas a capacidade futura e grava a decisão. O Copilot pode propor ações e gerar rascunhos para revisão humana.

## Como a previsão foi avaliada

O treinamento gera campanhas sintéticas separadas dos CSVs de demonstração. O pipeline compara Baseline estatístico, Random Forest, XGBoost, LightGBM e CatBoost, com regressão convencional e Poisson quando aplicáveis. Também compara atributos básicos e atributos temporais, como crescimento de cliques, aceleração e conversão recente.

As partições são separadas por campanha: **1.080 para treino, 240 para seleção, 120 para calibração e 360 para teste final**. A busca de hiperparâmetros usa validação cruzada agrupada por campanha. A escolha do modelo minimiza o MAE na validação. A calibração usa resíduos por faixa de hora para estimar P10, P50 e P90. A faixa agregada no painel soma os limites individuais das campanhas. Sua cobertura deve ser interpretada no nível da campanha, que foi o nível avaliado.

| Resultado nos dados sintéticos | Pré-campanha | Durante a campanha |
| --- | ---: | ---: |
| Modelo selecionado | Baseline estatístico | Baseline estatístico |
| MAE no teste final, em pedidos | 145,72 | 41,30 |
| Cobertura observada da faixa P10–P90 | 70,56% | 79,66% |

MAE é o erro absoluto médio. A cobertura nominal da faixa P10–P90 é 80%. O teste de alertas operacional obteve **88,24% de precisão**, **100% de recall** e **12 horas virtuais de antecedência mediana** em 90 produtores simulados. Esse teste mede a identificação de filas acima da capacidade até a hora 24. O [relatório de métricas](data/models/metrics.json) inclui a comparação completa, RMSE, WAPE, custo de execução, versões das bibliotecas e resultados por cenário.

## Configuração opcional do Groq

Use [.env.example](.env.example) como referência e configure `GROQ_API_KEY` no ambiente do backend ou no arquivo local `.env`. O modelo padrão é `openai/gpt-oss-20b`. Em um ambiente com a chave configurada, `python -m groq_client` faz uma chamada mínima de verificação. Para desativar a integração, use `GROQ_ENABLED=false`.

O Copilot recebe o contexto operacional e pode consultar ferramentas com argumentos validados para obter dados de campanhas, creators, produtores e alertas ou simular vagas adicionais. O backend valida e registra a resposta estruturada, incluindo evidências e recomendações. Alertas altos ou críticos acionam análises automáticas deduplicadas por rodada, alerta e gravidade. Também há análises sob demanda e resumo opcional no encerramento com `GROQ_SUMMARY_AT_END=true`.

O consumo tem limite de 20 requisições por sessão, com intervalo mínimo de 10 segundos. `GROQ_GLOBAL_DAILY` define o teto de requisições em 24 horas e inclui análises automáticas e etapas de ferramentas. Em caso de HTTP 429, a fila respeita a espera indicada pela API. O status exibido no Copilot reflete a última requisição registrada. A chave deve ficar no ambiente local ou nos segredos do serviço de backend.

## Deploy no Render com Docker

O [Blueprint](render.yaml) configura um único Web Service Docker no plano Free. No Render, selecione o repositório como origem de um Blueprint. Na configuração manual, escolha **Web Service → Docker → Free**, use o [Dockerfile](Dockerfile) da raiz e configure a verificação em `/_stcore/health`. Inclua os CSVs de `data/demo` e os artefatos `data/models/selected.joblib` e `data/models/metrics.json` na revisão enviada para o build.

O [supervisor](render_start.py) inicia o backend e espera a primeira atualização do banco antes de subir o Streamlit em `0.0.0.0`, na porta indicada por `PORT`. Os dois processos usam `/runtime/youflow.sqlite3`. Se um deles encerrar ou o backend parar de atualizar o sinal de atividade, o supervisor encerra o outro e sai com erro. No contêiner, a inicialização exige os artefatos já treinados.

Deixe `YOUFLOW_PUBLIC=true` para a avaliação. O replay compartilhado avança sozinho e reinicia 30 segundos após encerrar. As conversas e os cenários gerados usam suas próprias sessões. Para ativar o Copilot, cadastre `GROQ_API_KEY` como variável secreta no Render, ajuste `GROQ_ENABLED=true` e mantenha ou altere `GROQ_MODEL`. A chave é repassada ao backend. O modo convencional funciona com `GROQ_ENABLED=false`.

O plano Free tem 512 MB de RAM, pode suspender o serviço após 15 minutos sem tráfego e usa armazenamento temporário. Após suspensão, reinício ou novo deploy, o SQLite pode ser perdido, incluindo diagnósticos, contadores locais de consumo e intervenções. O backend recria o banco e inicia a demonstração a partir dos CSVs incluídos na imagem. O contêiner limita as threads das bibliotecas numéricas para reduzir a pressão sobre a instância. [Planos de computação do Render](https://render.com/docs/compute-plans) · [Limites do plano Free](https://render.com/docs/free)

Para simular o contêiner do Render localmente:

```sh
docker build -t youflow-render .
docker run --rm --memory=512m -p 8501:8501 -e PORT=8501 -e GROQ_ENABLED=false youflow-render
```

## Docker Compose local, testes e limites

Para rodar os dois serviços em um host com Docker Compose:

```sh
docker compose up --build
```

O [Compose](compose.yaml) compartilha o SQLite em um volume e expõe o Streamlit na interface local em [localhost:8501](http://localhost:8501). Para disponibilizar a demonstração externamente, use um proxy HTTPS e configure explicitamente `YOUFLOW_PUBLIC=true`. Nesse modo, o replay é compartilhado em leitura, reinicia automaticamente e visitantes podem consultar e simular sem aprovar alterações na rodada. Conversas e cenários gerados são separados por sessão.

Rode a suíte na raiz do projeto, com o ambiente Python ativo:

```sh
python -m unittest discover -s tests -v
```

Os testes cobrem o replay, a previsão, os alertas, a aprovação humana, a fila do Copilot e a navegação no Streamlit. Chamadas externas são simuladas nos testes do Groq. Os resultados de previsão, cobertura e alertas medem a qualidade neste ambiente sintético. Em uma operação real, seriam necessárias calibração com dados reais e validação das decisões com os responsáveis pela expedição.
