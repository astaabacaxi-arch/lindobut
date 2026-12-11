# iTinder — bot de match no Discord

Bot de matchmaking em **Components V2**: painel fixo com fila de texto/call, casamento por
compatibilidade (idade + gênero), canal privado por dupla, timer com aviso de continuação e
encerramento manual. Todo o código é Python + discord.py; hospedagem e persistência rodam
em GitHub Actions (ver abaixo).

> **Segredos:** o repositório é público de propósito (portabilidade). Nada de token aqui.
> `DISCORD_TOKEN`, `GUILD_ID` e `GITHUB_TOKEN` vivem **só** nos GitHub Secrets
> (`Settings → Secrets and variables → Actions`). Nunca commitar `.env`, token ou URL com
> credencial. `itinder.db` é commitado de propósito (é a persistência) — só o banco, nunca
> código com segredo.

## Fluxo do usuário

1. **Painel** — mensagem única e fixa no canal `ᰔ` (canal 1580313692598178022,
   mensagem 1580560299491205193). Botões: `💬 fila de texto`, `🎧 fila de call`,
   `⚙️ editar perfil`, `🚪 sair das filas` (custom_ids `btn_fila_texto`, `btn_fila_call`,
   `btn_perfil`, `btn_sair`). O painel é re-postado **nunca** — só editado via PATCH.
2. **Perfil** — modal com gênero, quem procura (multi), idade e faixa alvo (14–30).
   Salva em `profiles`. Sem perfil completo não entra na fila.
3. **Fila** — clicar de novo **não sai** (responde "você já tá na fila"); sair é só pelo
   botão vermelho. A fila é persistida na tabela `fila` e restaurada no boot (sobrevive a
   restart do runner). Cooldown de 30s após sair de match.
4. **Match** — dois compatíveis na mesma fila → canal de texto privado (`@everyone` sem
   view; só os dois + bot). **Sem categoria** — canais vão pra raiz do servidor.
   Tipo `call` cria também canal de voz com as mesmas permissões e move quem está em call.
   Card de match (banner `assets/banner.png`): perfis como lista com **menção dentro**
   (`- 👦 <@id> • 19 anos • homem`), nota itálico `*a conversa acaba em 25 minutos*`
   (`1 hora` no call), separador e botão `encerrar` (`btn_encerrar`, trava de 30s).
5. **Timer** — texto 25 min (`MATCH_TIMER_TEXTO=1500`), call 1 h (`MATCH_TIMER_CALL=3600`).
   Com 1 minuto de resto manda o card de aviso (`btn_continuar`): menções dentro
   (`- 👦 <@id> • ?` vira `- 👦 **nome** • ✅` ao confirmar). Dois confirmados → estende
   o tempo. Tempo esgota → apaga canal (e voz, se houver).
6. **Restauração** — `match_sessions` abertas voltam a rodar o timer após restart;
   canais órfãos (topic `Match ...` sem sessão) são apagados no boot.

## Arquivos

| Arquivo | Papel |
| --- | --- |
| `bot.py` | toda a lógica (painel, filas, match, timer, cards, persistência) |
| `db.py` | SQLite: `profiles`, `matched_pairs`, `match_sessions`, `fila` |
| `config.py` | config por env: `DISCORD_TOKEN`, `GUILD_ID`, `MATCH_TIMER_TEXTO`, `MATCH_TIMER_CALL`, `COOLDOWN_SECONDS`, `DB_PATH` |
| `assets/banner.png` | banner do card de match (anexado como `attachment://banner.png`) |
| `assets/panel_banner.png` | banner do painel (referenciado no PATCH via `attachment://panel_banner.png`) |
| `.github/workflows/run.yml` | hospedagem do bot (supervisor) |
| `.github/workflows/validate.yml` | `py_compile` de bot/db/config (dispatch manual) |

## Design dos cards (Components V2)

- Container com accent `#FFA9E0` (`config.ACCENT_COLOR`); texto vive em `TextDisplay`
  (markdown: `##` bold-nick, `- ` lista, `*itálico*`).
- Mensagem V2 (`flags 32768`) **não aceita** `content`/`embeds` — menção pingante tem que
  estar **dentro** do card. Menções em `TextDisplay` notificam normalmente.
- IDs fixos (não mudar sem necessidade): `btn_fila_texto`, `btn_fila_call`, `btn_perfil`,
  `btn_sair`, `btn_encerrar`, `btn_continuar`. Views com `timeout=None` + `add_view` no
  `on_ready` pra sobreviver a restart.
- Emojis de gênero: homem/trans 👦 · mulher/trans 👩 · não-binário 🧑 · agênero ⚪ ·
  fluido 🌈 (`GENERO_EMOJI`).
- Nomes exibidos = **apelido** (nick → display name), nunca username da conta.
- Rótulos só `encerrar` e `continuar`; clique repetido não repete mensagem.
- Fora de escopo (não implementar): denunciar, idioma, bloquear.

## Deploy (GitHub Actions)

`run.yml` — supervisor em loop: clone → `pip install` → `python bot.py` com
`timeout -k 10 355m` → espera 5s → re-clona → roda de novo. Aos 354 min re-dispatcha a
própria workflow (antes do cap de 6h) e sai. `schedule: '37 */5 * * *'` é rede de segurança
(com checagem de run ativa antes de subir outra). `concurrency.cancel-in-progress: false`
(nunca matar a run atual manualmente sem pedido).

Env do job: `DISCORD_TOKEN`, `GUILD_ID`, `GITHUB_TOKEN` (secrets) e `DB_PATH=itinder.db`.

**Persistência:** a cada ~2 min (e em eventos de match) o bot faz
`git add -f $DB_PATH && git commit && git push` — por isso o `.gitignore` tem `*.db`
(forçado na hora) e o push usa `GITHUB_TOKEN` via URL montada em runtime
(`REPO_PUSH_URL`, nunca gravada em arquivo).

### Segredos necessários no repo

| Secret | Valor |
| --- | --- |
| `DISCORD_TOKEN` | token do bot (Developer Portal → Bot → Reset/Copy) |
| `GUILD_ID` | id do servidor (1580306188665622793 neste setup) |
| `GITHUB_TOKEN` | automático (permissão `contents: write`) |

## IDs operacionais (setup atual)

- Guild: `1580306188665622793`
- Painel: canal `1580313692598178022`, mensagem `1580560299491205193`
- Preview de cards: canal `1580999589677502545` (`preview-match`)
- Contas de teste: `1555892959537401878` e `1562103733654134934`

## Banco (`itinder.db`, DB_PATH)

- `profiles(user_id, nome, idade, idade_min, idade_max, genero, procurando)`
- `match_sessions(channel_id, voice_id, u1, u2, tipo, started_at, duration, ended)`
- `matched_pairs(user_low, user_high, created_at)` — histórico de quem já casou
- `fila(tipo, user_id)` — fila persistida (texto/call)

## Gotchas (não re-descobrir)

- Chamada direta à API do Discord **exige** header `User-Agent` (senão 403/1010).
- discord.py ≥ 2.6: `ui.LayoutView`, `ui.Container`, `ui.MediaGallery(MediaGalleryItem(...))`,
  `ui.Separator`, `ui.TextDisplay`. `MediaGalleryItem` importa de `discord.components`.
- `send(view=LayoutView)` com arquivo: passar `file=` no `send` (o discord.py não coleta
  arquivo de item de view). `content` não-vazio + V2 = 400.
- Editar card V2: montar view nova e `message.edit(view=...)`; PATCH multipart
  (`payload_json` + `files[0]`) quando precisa trocar a imagem do painel.
- `perfil_completo` exige 14≤idade≤30 e faixa válida; `compativel` é mútuo
  (idade cruzada + gênero aceito nos dois lados via `PROCURANDO_MATCH`).
- Botões são stateless: estado vive em `matches_ativos` + banco, não na instância da view.
