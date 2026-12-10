# PREVIC — o que cada fundo de pensão (EFPC) investe

Frente **separada** do modelo de pares do IBRA. O pacote `previc_data` (`PREVIC/src/`) baixa os
dados abertos da PREVIC e da CVM e monta, por entidade e por plano:

1. **Alocação por tipo de ativo** (mensal, desde jan/2020): Demonstrativo de Investimentos (DI).
2. **Look-through dos fundos exclusivos** até o ativo final (ações por ticker, títulos públicos,
   crédito etc.): CDA da CVM, fundo dentro de fundo, nível a nível.
3. **Ficha de cada fundo pelo CNPJ**: tipo, classe CVM, **classe ANBIMA**, gestor, taxa de
   administração e performance, **retorno de 12, 24 e 36 meses**.

O `pairs_ibra` não importa nada daqui, e o contrário também não acontece.

## Como rodar

```bash
pip install -e ".[dev]"
apt-get install -y unar          # os pacotes antigos do DI (2020–2023) são .rar
python PREVIC/scripts/build_previc.py                    # tudo; look-through do último mês do DI
python PREVIC/scripts/build_previc.py --months 202506 202512
python PREVIC/scripts/export_dashboard.py                # CSVs do dashboard
```

A primeira rodada baixa cerca de 2 GB e leva uns 10 minutos (o gov.br derruba conexões; o
download tenta de novo sozinho). As seguintes usam o cache em `PREVIC/data/raw/` e levam ~2 min.

## Dashboard

`PREVIC/dashboard/index.html` é a página do dashboard (Claude, tipo "Data"), com as abas Visão
geral, Planos, Fundos (ficha CVM/ANBIMA, taxas e retornos, com filtros por EFPC, nível, tipo,
classe ANBIMA e busca) e Ações via fundos. Os dados são os quatro CSVs de `export_dashboard.py`,
anexados ao dashboard. Para atualizar: rodar `build_previc.py` e `export_dashboard.py` e
substituir os arquivos em Fontes (ou pedir ao Claude para reenviar).

## Fontes

| Dado | Onde | Observação |
|---|---|---|
| DI (Demonstrativo de Investimentos) | PREVIC, Dados Abertos → Demonstrativos Investimentos | um pacote por semestre, CSV mensal |
| Balancetes de planos | PREVIC, Dados Abertos → Balancetes Contábeis | só para o cadastro: sigla, modalidade, situação |
| CDA (carteira dos fundos) | `dados.cvm.gov.br/dados/FI/DOC/CDA` | mensal desde 2023; anual em `HIST/` até 2022 |
| Cadastro de fundos | `dados.cvm.gov.br/dados/FI/CAD` (`registro_fundo_classe.zip`, `cad_fi.csv`) | classe ANBIMA vem daqui |
| Taxas | `dados.cvm.gov.br/dados/FI/DOC/EXTRATO` | extrato mais recente de cada CNPJ |
| Cotas | `dados.cvm.gov.br/dados/FI/DOC/INF_DIARIO` | cota de fim de mês → retornos |

O site da PREVIC é Plone/Volto: a lista de arquivos sai em JSON trocando `/previc/pt-br/` por
`/previc/++api++/pt-br/` (`catalog.py`), sem navegador. Ele responde 401 sem User-Agent de navegador.

A classe ANBIMA saiu do cadastro público da CVM, sem a API da ANBIMA (paga). Ponderado pelo
valor investido em dez/2025, os fundos exclusivos das EFPC têm classe ANBIMA em 99%, retorno de
12 meses em 99% e taxa de administração em 83%.

## Formato do DI

`DATA BASE;MATRICULA DA EFPC;CNPB;TIPO DO ATIVO;VALOR TOTAL;CNPJ_FUNDOS_EXCLUSIVOS`. Sem
cabeçalho desde 2022.

- Granularidade **EFPC × plano × tipo de ativo**. Não há código do ativo: a linha `ACOES` é o
  total de ações da carteira própria (na PREVI, R$ 52 bi, sem dizer quais). Só o que está dentro
  de fundos exclusivos chega ao ticker, pelo look-through.
- `CNPJ_FUNDOS_EXCLUSIVOS` vem só nas cotas de fundos exclusivos. Cotas sem CNPJ são fundos
  abertos, sem identificação.
- O PGA usa o CNPB `9970000000` em todas as entidades: a chave de plano é (`cod_efpc`, `cnpb`).
- O DI só tem códigos. A sigla da entidade vem do balancete de planos (voto pelo valor; planos em
  transferência de gerenciamento aparecem em duas siglas).

## Tabelas (`PREVIC/data/processed/`, não versionado)

| Arquivo | Conteúdo |
|---|---|
| `di.parquet` | DI completo (1,1 milhão de linhas, 2020-01 a 2025-12) |
| `planos.parquet` · `entidades.parquet` | cadastro de planos e sigla de cada EFPC |
| `alocacao.parquet` | R$ e % por tipo de ativo, por EFPC e mês |
| `lookthrough_AAAAMM.parquet` | cada plano × ativo final, com o nível da cadeia de fundos |
| `fundos_expo_AAAAMM.parquet` | R$ de cada plano em cada fundo da cadeia (nível 0 = exclusivo) |
| `acoes_AAAAMM.parquet` | ações à vista via fundos exclusivos, por EFPC × ticker |
| `fundos.parquet` | ficha dos fundos (CVM/ANBIMA, taxas, retornos, alertas) |
| `resumo.md` | maiores EFPC e maiores posições em ações |

## Look-through: como fecha

A fração do plano no fundo F é `valor_DI / PL_F`. Ela multiplica cada posição de F; as cotas
que F tem de G propagam `fração_F × valor_F→G / PL_G`. Posições passivas (vendidas, a pagar,
exigibilidades) entram negativas. O que não fecha vira linha explícita, para a soma bater com o
DI: `FUNDO_SEM_CDA`, `PROFUNDIDADE_MAXIMA` (ciclos) e `RESIDUO` (caixa, defasagem, posições
confidenciais). Em dez/2025, 98% do valor em fundos exclusivos foi identificado.

## Ressalvas

- O CNPJ dos fundos exclusivos só passou a ser informado de fato no DI em jul/2021 (de ~25% para
  ~70% do valor em cotas). Antes disso, exclusivo × aberto não é confiável.
- O DI tem cerca de 6 meses de defasagem: o 2º semestre de 2025 saiu em jun/2026.
- A CDA permite adiar a divulgação de posições (confidencialidade). Elas aparecem no resíduo.
- Retornos são da cota (líquidos de taxas) até o último mês completo, não até a data do DI.
- `alerta` marca valores provavelmente errados na fonte (taxa > 10% a.a., retorno anual
  médio > 100%); o dado não é alterado.
