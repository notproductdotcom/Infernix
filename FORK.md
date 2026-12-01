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

## Prompt per l'agente locale

Da incollare come primo messaggio di un agente che lavora sulla macchina, nella cartella del motore.

---

Sei sulla macchina che fa girare Infernix in Docker (`/l33tcore/l33t-Engines/Infernix`, avvio con
`./infernix.sh swift sweat`). Hardware: Ryzen 9 9950X3D, RTX 5090 32 GB PCIe 5.0 x16, 62 GB RAM, CachyOS. Modello:
Swift 1.5 Qwen3.8-Flash-Next NVFP4 Dense8, drafter DFlash2, KV nvfp4, 2 corsie, contesto 262K. Il motore è il
branch `x3d` del fork `notproductdotcom/Infernix`; leggi `FORK.md` nel clone `/home/jo/Projects/Infernix-x3d`
prima di tutto. Note di tuning della macchina: `NOTES.md` e `MEASUREMENTS.md` nella cartella del motore.

Compito: misurare se le tre novità del fork aumentano i token/s in decode, e lasciare la configurazione migliore.
Non modificare il codice del motore. Non usare opzioni che cambiano l'output (`--expert-tail-skip`,
`--a8-activations`, `--a16-activations`, KV sotto nvfp4). `vision` resta acceso. Non toccare `mem_limit`,
`--ram-free-mib`, `--host-context-mib`.

**Passo 0, build.** `./infernix.sh status` deve mostrare una build di `x3d` con l'ultimo commit di `origin/x3d`
(`git -C /home/jo/Projects/Infernix-x3d log --oneline -1 origin/x3d` dopo un `git fetch`); se no, segui "Build sulla
macchina" in `FORK.md`. Verifica all'avvio che il log non abbia errori e che, senza switch, non compaiano i righi
`CPU warming` né `CPU expert team placement`.

**Passo 1, traccia e recall (decide il passo 3).** Avvia con `--route-trace /state/routes-<data>.bin` aggiunto a
`I_ARGS` e lavora normalmente per 1-2 ore con il tuo workload agentico reale. Poi, nel clone, con Python 3.11 e
numpy (un Python 3.11 o più recente):

```bash
python3 -m tools.expert_cache_replay.warm_recall /work/l33thub/Models/Cache/routes-<data>.bin --per-layer 2,4,8 --ahead 3
```

Riporta recall, precision e MiB della finestra per ogni `per_layer`. Regola: il warming vale l'A/B solo se un
`per_layer` ha recall almeno 30 % con una finestra sotto ~80 MiB. Se nessuno ci arriva, salta il passo 3 e scrivilo.
Togli `--route-trace` alla fine (scrive su disco a ogni round).

**Passo 2, placement.** A/B del team CPU, uno switch per arm in `compose.yaml`: nessuno (baseline), `ccd,8`,
`ccd,12`, `vcache,8`, `default,10` (solo il numero di worker, non pinnati). Per ogni arm un riavvio.

**Passo 3, warming.** Sul miglior placement del passo 2 (preferisci `vcache,8` se è entro il rumore dal migliore),
A/B di `INFERNIX_TMP_CPU_WARM` con il `per_layer` scelto al passo 1 e `ahead` 2, 3, 4.

**Metodo, vincolante.** Stessi prompt per ogni arm: codice, prosa italiana, tool-call agentico ripreso dalla prefix
cache a 100-150K di contesto, prompt corto 2-8K; almeno 512 token generati; temperatura 0 e una ripetizione a 0,8.
Alternanza ABAB, almeno 5 coppie per arm: la deriva tra sessioni qui è ±5-11 %, sotto il 10 % con meno coppie non
è un risultato. Metrica primaria: `decode tok/s` del rigo `req#N done`. Secondarie: acceptance DFlash2, `expert
cache % hit`, TTFT, e dai `/metrics` i delta per token di `infernix_expert_cache_cpu_served_total` e `_hits_total`.
Con il fork il rigo `throughput` mostra un `host %` vero: riportalo. Scarta il primo arm di ogni sessione a cache
fredda. Confronta le coppie con `tools/infernix_ab_compare.py` del bundle di revisione.

**Report.** Scrivi `docs/misure/<data>.md` nel clone: per ogni arm comando, righi di avvio rilevanti, tabella delle
coppie, media e deviazione, verdetto. Includi i risultati sfavorevoli. Chiudi con la configurazione raccomandata
per `compose.yaml` e lasciala attiva solo se batte la baseline oltre il rumore; aggiorna `NOTES.md` con il perché.

---

## Prossimi lavori possibili (non fatti)

- **Predittore del layer successivo lato GPU.** Se la recall del predittore di sequenza è bassa, l'alternativa del
  design è applicare il router del layer l+1 all'ingresso del layer l sulla GPU e pubblicarne la top-16. Richiede
  modifiche ai kernel del router: da fare solo dopo i numeri del passo 1.
- **Copie di crescita del KV pigre.** Con il layout `exclusive` e 2 corsie la RAM tiene ~1.400 copie doppie di
  esperti in VRAM, nel caso il KV cresca. Leggerle dal disco solo quando il KV cresce davvero libererebbe ~1.400
  esperti distinti in RAM.
