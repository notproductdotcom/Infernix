# Fork notproductdotcom/Infernix

Fork di [Wallawalla47/Infernix](https://github.com/Wallawalla47/Infernix) per una macchina sola: Ryzen 9 9950X3D
(due CCD, 96 + 32 MiB di L3), RTX 5090 su PCIe 5.0 x16, 62 GB di RAM, CachyOS, modello Swift 1.5 Qwen3.8-Flash-Next
NVFP4 Dense8 con DFlash2. Questo file documenta **solo** quello che il fork cambia; tutto il resto è upstream e i
suoi docs valgono così come sono.

Obiettivo: più token/s in decode **senza cambiare un bit dell'output**. Niente opzioni lossy. Ogni novità di
comportamento è dietro uno switch ambiente spento di default: con gli switch spenti il motore fa esattamente quello
che fa upstream, quindi una sola build basta per tutti gli A/B.

## Branch

| branch | contenuto |
|---|---|
| `main` | upstream, nessuna modifica |
| `x3d` | i tre commit sotto, sopra `main` |

A ogni release upstream: `git fetch upstream && git rebase upstream/main x3d`. I commit toccano pochi file del
percorso esperti, quindi i conflitti attesi sono rari.

## Cosa cambia

**1. L'attesa della GPU nel decode è contata come tale** (`fix(qwen4_exp)`, nessuno switch). Upstream conta tutto
il round di Flash-Next come lavoro host: il rigo `throughput` mostra `host 100 %` in decode qualunque sia la
modalità di sync, e `request_done.engine_timing.device_wait` è zero. Ora le attese su proposta del drafter, token
campionati e risultati della verifica finiscono in `device_wait`. Solo osservabilità: serve a leggere quanto lavoro
host c'è davvero tra un round e l'altro.

**2. Placement del team CPU consapevole dei CCD** (`INFERNIX_TMP_CPU_PLACEMENT`). La topologia ora legge da sysfs
il dominio L3 di ogni core e la sua dimensione. Due modi nuovi oltre a quelli upstream:

| valore | cosa fa |
|---|---|
| `ccd,<n>` | n worker, uno per core, alternati tra i due CCD partendo da quello con la L3 più grande: usa la banda RAM di entrambi i CCD |
| `vcache,<n>` | n worker, prima tutti i core del CCD con la V-cache, poi l'altro: tiene i dati dei miss nella L3 da 96 MiB |

Upstream: 6 worker non pinnati. Il rigo di avvio `CPU expert team placement: ...` mostra i core scelti. Ogni
placement nuovo misura una volta la velocità del team e la salva in `<expert-state>.cpu-rates`.

**3. Warming dei miss previsti nella cache CPU** (`INFERNIX_TMP_CPU_WARM=<per_layer>[,<ahead>]`). È l'opzione H2
del design upstream (§10.4), mai costruita. Prima di ogni round il motore pubblica i record in RAM degli esperti
che il predittore di sequenza di routing si aspetta per quel round **tra quelli non in VRAM**, `per_layer` per layer
e corsia. I worker CPU, mentre aspettano un miss, ne fanno il prefetch a blocchi da 16 KiB, solo per i prossimi
`ahead` layer (default 3) rispetto a dove è arrivata la GPU, e si fermano appena arriva lavoro vero. Un miss
azzeccato si calcola dalla cache (pochi µs) invece che dalla RAM (~40 µs). Prefetch è solo un suggerimento alla
CPU: nessun bit cambia. Il rigo di avvio `CPU warming: ...` conferma che è attivo.

Va con `vcache`: il prefetch porta i record nella L3 del CCD su cui girano i worker, e solo il CCD0 ha i 96 MiB.

**Strumento**: `tools/expert_cache_replay/warm_recall.py` misura offline, su una traccia di routing registrata sulla
macchina (`--route-trace`), quale quota dei miss la lista del warming avrebbe nominato (recall), quanto spreca
(precision) e quanti MiB occupa la finestra. Decide se vale l'A/B e con quale `per_layer`.

**4. Finestra di lettura della copia dei miss via PCIe** (`INFERNIX_TMP_STAGE_CTAS=<n>`, 1-170, default 16). I miss
che la GPU non lascia alla CPU li copia in VRAM un kernel di staging che legge la RAM attraverso il PCIe con `n` blocchi,
ciascuno con 16 KiB in volo: la banda è la finestra (`n` x 16 KiB) divisa per la latenza delle letture. Upstream ha
fissato 16 blocchi su una 5090 a PCIe 5.0 x8, dove bastavano a saturare il link (32 misuravano -1,7 %). L'anatomia del
round del 2026-11-30 (branch `measurements`) ha misurato su questa macchina, a x16, lo staging come la parte più grande
del round (3,3-5,9 ms): lo switch serve a provare finestre più larghe. Stessi bit. Misurato il 2026-12-01: nessun
guadagno, perché 16 blocchi saturano già il link (vedi gli esiti sotto); resta solo per riprodurre la misura.

## Esiti misurati

| data | cosa | esito |
|---|---|---|
| 2026-11-30 | placement `ccd,8` e `vcache,8` | decode invariato entro il rumore; `ccd,8` -3,7 % sul contesto lungo. Spenti. |
| 2026-11-30 | warming dei miss previsti | recall del predittore 12-19 %, sotto la soglia del 30 %: A/B non fatto. Spento. |
| 2026-11-30 | anatomia del round | GPU occupata 98 %, attesa della CPU 5-8 %, host tra i round circa 0; la voce più grande è lo staging via PCIe |
| 2026-12-01 | `INFERNIX_TMP_STAGE_CTAS` 32, 48, 64 | decode invariato entro il rumore (+0,3 / +0,4 / +1,0 %), round non più corti. Spento. |
| 2026-12-01 | sonda GPU, sezione `zerocopy` | DMA 57,9 GB/s; letture zero-copy degli SM 53,8 GB/s già a 16 blocchi, ferme da 32 in su; con 8 thread CPU che leggono la RAM entrambe scendono a 37-38 GB/s. Il link e la copia non sono il limite: lo è la RAM condivisa con la CPU. |

I rapporti completi sono sul branch `measurements`, cartella `measurements/`.

## Cosa è verificato e cosa no

Verificato in un container Linux senza GPU (CPU con AVX-512 VNNI, CUDA 13.4.92): tutti i file del motore toccati
compilano; test della topologia con una sysfs finta di 9950X3D; test della coda di warming (finestra, salti,
sostituzione, worker concorrenti) e dei bit di un team che scalda contro `expert_forward`, anche sotto
ThreadSanitizer; test del team upstream; test C++ e Python del predittore; test del replay (29 su 29).

Non verificato: il link completo di `infernix-serve` (richiede tutti i kernel CUDA, lo fa la build Docker) e
**qualsiasi effetto sui token/s**, che si misura solo sulla 5090.

## Build sulla macchina

Installazione attuale (2026-11-30):

| cosa | dove |
|---|---|
| clone del fork | `/home/jo/Projects/Infernix-x3d`, `origin` = il fork, `upstream` = Wallawalla47/Infernix |
| branch attivo nel clone | `x3d`: deve restare quello attivo, perché `update` fa `git reset --hard <ref>` sul branch attivo |
| sorgente del motore | `INFERNIX_SRC=/home/jo/Projects/Infernix-x3d` in `/l33tcore/l33t-Engines/Infernix/.env` |
| `.env` di prima del fork | `/l33tcore/l33t-Engines/Infernix/.env.before-x3d` |
| immagine di prima del fork | `infernix:rollback-20261130-1103` (`windows-2026.11.27`) |

Per compilare l'ultima versione di `x3d` pubblicata sul fork:

```bash
cd /l33tcore/l33t-Engines/Infernix
setsid nohup ./infernix.sh update origin/x3d >/dev/null 2>&1 &
```

`update` fa `git fetch` del fork, porta `x3d` su `origin/x3d`, ferma il motore e ricompila (6-10 minuti); **non**
riavvia il motore. Se l'ultima build ha già lo stesso nome (`./infernix.sh status`), aggiungi `--forza`. Esito:
`tail -n 5` dell'ultimo `upgrade-*.log` (su CachyOS `ls` è `eza`: usa `command ls -t`). Poi
`./infernix.sh swift sweat`.

Tornare al motore di prima del fork:

```bash
cd /l33tcore/l33t-Engines/Infernix && cp .env.before-x3d .env && ./infernix.sh rollback && ./infernix.sh swift sweat
```

La base del fork è `main` upstream, più recente del `windows-2026.11.27` che girava prima: il confronto giusto è
**dentro la stessa build**, switch spenti contro switch accesi, non contro l'immagine vecchia. Il log del motore
scrive gli orari in UTC.

Gli switch vanno in `compose.yaml`, sotto `environment:`:

```yaml
      INFERNIX_TMP_CPU_PLACEMENT: "vcache,8"
      INFERNIX_TMP_CPU_WARM: "4,3"
```

## Valutazione sui dati raccolti (2026-12-01)

Tutte le cifre vengono da `measurements/` sul branch `measurements`: anatomia del round (nsys + orologio del motore),
sonda GPU, A/B del placement e dei blocchi di staging.

**Il round.** Agentica 118K: 13,9 ms medi, 2,36 token per round, 170 tok/s. Corta 5K: 14,9 ms, 2,47, 166 tok/s.
GPU occupata il 98 % del round, host tra i round 9 µs. Esperti per round: 782 in VRAM, 75 calcolati dalla CPU,
18 copiati via PCIe (corta: 775 / 86 / 35).

**Il percorso miss, tempo davvero scoperto nel round** (nessun altro kernel in corso):

| parte | agentica | corta |
|---|---:|---:|
| copia dei miss via PCIe | 0,85 ms | 2,0 ms |
| attesa della CPU | 0,63 ms | 0,76 ms |
| promozioni in VRAM | 0,59 ms | 0,62 ms |
| totale | 2,1 ms (18 %) | 3,4 ms (25 %) |

È il tetto di ogni lavoro su CPU, PCIe e RAM: con tutti gli esperti in VRAM il round sarebbe più corto del 18-25 %.
Il resto è aritmetica del modello sui kernel GPU.

**Il pavimento di calcolo.** I round a larghezza 1 con meno miss durano 8,0 ms; il design di upstream prevede 4,5 ms
(obiettivo) e 6,2 (prudente). I due kernel degli esperti stanno al 76-79 % del limite HBM più i ~5 µs fissi per
lancio (`gate_up_nmma4` 27 µs per 26 MB, `down_nmma4` 17 µs per 13 MB). Il margine sta nei ~400 kernel piccoli per
round da 6-10 µs, dominati dal costo fisso: è l'opzione H1 di upstream (megakernel), settimane di lavoro e stessa GPU
dell'autore, quindi nessun vantaggio nostro.

**I round larghi costano il doppio di quanto il motore assume.** Round agentico per token verificati: 1 → 9,6 ms,
2 → 11,0, 3 → 12,3, 4 → 16,0, 5 → 18,7, 7 → 23,4. La colonna in più costa 0,14-0,15 di un round semplice fino a 3
colonne (come la tabella dei costi di `--draft-tokens auto`), poi 0,29-0,38. I round da 4 colonne in su sono il 32 %
dei round e il 45 % del tempo. I token accettati per larghezza non sono registrati: l'effetto netto va misurato.

**Chiuso dai dati:** placement CPU, warming, finestra di copia, host, finestra PCIe (il link rende 58 GB/s in DMA e
54 in zero-copy già a 16 blocchi), VRAM (piena), RAM (è il collo condiviso: 70 GB/s letti dalla CPU, PCIe a −35 %
quando la CPU legge; già a EXPO).

**Aperto, in ordine di valore misurabile, tutte opzioni esistenti e a bit identici:**
1. larghezza di verifica: `--draft-tokens 3` oppure `--spec-min-p 0.3` al posto di 0.15;
2. ripartizione dei miss: `INFERNIX_TMP_LINK_SHARE=0.2` (meno copie via PCIe, più CPU); stima +5 % agentica, +10 %
   corta, se la RAM regge;
3. una corsia sola (`max-concurrency = 1`): il KV della seconda corsia toglie ~380 frame alla cache a 118K.

Stima complessiva se tutte pagano al massimo: +15-20 %; minimo zero. Oltre: solo kernel GPU, cioè upstream.

## Prompt per l'agente locale: campagna larghezza di verifica + ripartizione dei miss

Da incollare in una sessione nuova dell'agente sulla macchina. In inglese come gli altri.

---

Read `/l33tcore/l33t-Engines/Infernix/tuning/x3d/BRIEF.md`, `STATE.md` and `README.md` first, and follow BRIEF's
rules, including "Publish results to the fork". Do not restart the engine yourself. The user's shell is fish (no
`<<EOF` heredocs). The reasoning behind this campaign is `FORK.md`, section "Valutazione sui dati raccolti".

## Arms

All are existing options and change no output bits. Two are command-line flags, not environment switches:
`prod.args` carries `--spec-min-p 0.15`, which an arm must replace, not duplicate.

| arm | change against production |
|---|---|
| `baseline` | none |
| `draft3` | `--draft-tokens 3` in place of `--draft-tokens auto` (the toml has `draft-tokens = "auto"`; the command line wins over the toml, so pass the flag in I_ARGS) |
| `minp30` | `--spec-min-p 0.3` in place of `--spec-min-p 0.15` |
| `share20` | `INFERNIX_TMP_LINK_SHARE=0.2` |

6 cycles, temperature 0, `--warmup-tokens 1024`, the same 4 prompt classes and CSV columns as the earlier campaigns.

## Tasks

1. Extend `ab-driver.py` and `start-engine.sh` so an arm can set command-line arguments as well as environment
   variables, with a syntax like `name::ENV=value` (as now) and `name::args=<replacement flags>`. An arg arm must
   replace a flag already in `prod.args` rather than append a second copy; check how `infernix-serve` treats a
   repeated flag before deciding. Dry-run every arm's final command line and show them to the user.
2. Startup proof: `draft3` and `minp30` show in the engine's `config ...` startup line (the resolved options);
   `share20` in the `kept N/256 (INFERNIX_TMP_LINK_SHARE...)` line (`cpu_rates.cpp`). Extend `check_startup`
   accordingly; the baseline must show `--spec-min-p 0.15`, `auto`, and the divisor rule.
3. Note for the analysis: `--draft-tokens 3` and a higher `--spec-min-p` change which rounds verify how many
   drafts, so acceptance and tokens per round move by design; the primary metric stays decode tok/s. Record
   tokens per round and rounds per second from the request log for every arm.
4. `window.sh --smoke --new-backup` first, user present; then the full run in resume mode from that backup. Never
   reuse an older backup folder.
5. As your last message give: the smoke command; its `tail`; the pass criteria; the full-run command with its
   duration estimate. Update `STATE.md` with the analysis instructions below. Launch the smoke run and end your turn.

## Analysis (a later, fresh session)

6. Paired decode tok/s per class and cycle against the baseline: mean, sd, t, signs, worst pair. Secondary: tokens
   per round, rounds per second, acceptance, CPU-served and PCIe-served jobs per round, decode ms per round,
   prefill and TTFT on the agentic class, `host`.
7. Publish to `measurements/<date>-width-and-share/`. Recommend a value for `config/swift.toml`, the profile or
   `compose.yaml` only if it wins beyond the noise, and ask the user before setting it.

---

## Prossimi lavori possibili (non fatti)

- **Una corsia sola**: A/B di `max-concurrency = 1` nel toml, se la seconda corsia si usa di rado.
- **Nsight Compute sui 6 kernel più pesanti**: banda raggiunta contro la HBM, per confermare che i kernel grandi sono
  al limite e i piccoli dominati dal costo fisso; esito da segnalare a upstream (è il suo M6).
- **Predittore del layer successivo lato GPU** per il warming: ha senso solo se cambia la premessa, perché il tetto
  di tutto il percorso miss è il 18-25 % del round.
- **Copie di crescita del KV pigre**: ~1.400 esperti distinti in più in RAM; vale per il prefill più che per il decode.
