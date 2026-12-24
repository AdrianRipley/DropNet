<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Guida a DropNet

[English](GUIDE.md)

DropNet è una **versione di prova**: nessun esperto esterno l'ha esaminata e non è ancora stata provata su
dispositivi veri. Questa guida dice come è pensata per funzionare.

## Che cosa fa e che cosa non fa

**Fa:** porta messaggi di testo cifrati da un dispositivo all'altro quando si incontrano, via Bluetooth,
rete locale o con un file. Non servono Internet, numero di telefono o account. Il tuo dispositivo porta
anche i messaggi di altre persone, senza poterli leggere.

**Non fa:**
- Non è adatta alle emergenze e non garantisce che un messaggio arrivi.
- Non è veloce: possono volerci ore o giorni.
- Non dà anonimato: chi è vicino può accorgersi che il tuo dispositivo partecipa.
- Non manda foto, audio o chiamate, e non ha gruppi.
- Non raggiunge chi è lontano, se nessun dispositivo fa la strada tra voi.

## Prima di partire

Fai tutto quando hai ancora Internet e, meglio, quando le persone sono insieme.

1. Installa DropNet: [Android](ANDROID.md), [iPhone, iPad e Mac](../apple/README.md),
   [computer e Raspberry Pi](../node/README.md). Un telefono Android può anche passare l'app a un altro
   telefono Android vicino («Passa l'app a qualcuno»).
2. Aggiungi le persone a cui vorrai scrivere (vedi sotto).
3. Controlla data e ora.
4. Manda un messaggio di prova con l'app aperta su tutti e due i dispositivi. Può volerci qualche minuto.

Al primo avvio DropNet spiega quali permessi servono e perché. Se ne rifiuti uno puoi usare il resto.

Le quattro parti sono le stesse ovunque: **Conversazioni** (sul telefono può chiamarsi Chat),
**Conversazione**, **Contatti** con **Il mio codice**, e **Rete**.

## Aggiungere una persona

**Vi dovete aggiungere a vicenda.** Chi riceve vede i tuoi messaggi solo se il tuo codice è tra i suoi
contatti verificati. Fino ad allora possono arrivare sul suo dispositivo, ma lì restano nascosti.

### Di persona
1. L'altra persona apre **Il mio codice**.
2. Tu apri **Contatti**, aggiungi un contatto e inquadri il suo codice con la fotocamera dell'app.
3. Alla domanda se il codice era sullo schermo di quella persona, lì con te, rispondi sì solo se è vero.
4. Fate lo stesso al contrario.

Il contatto risulta **Verificato**.

### A distanza
1. Copia il tuo codice (comincia con `dropnet:1:`) e mandalo. Contiene solo chiavi pubbliche.
2. L'altra persona lo incolla in DropNet e ti manda il suo.
3. Il contatto è **Da verificare**: non gli puoi ancora scrivere. Fatevi una chiamata in cui riconoscete le
   voci, o usate un altro canale di cui vi fidate già.
4. Confrontate il **numero di sicurezza**: tutti i 13 gruppi. Se coincidono, confermate. Se anche un solo
   gruppo è diverso, non confermare.

Il programma per computer non inquadra codici: lì si incolla il codice e si confronta il numero.

Se un contatto mostra **Codice cambiato**, l'altra persona può aver cambiato dispositivo o reinstallato
l'app, oppure qualcuno si sta spacciando per lei. Fino alla nuova verifica non vengono inviati messaggi a
quel contatto, e quelli che arrivano a suo nome restano trattenuti.

## Scrivere

Apri un contatto verificato, scrivi e invia. Un testo può occupare fino a 800 byte: circa 800 lettere,
meno con accenti ed emoji.

Scegli per quanto il messaggio può viaggiare: **1, 3 o 7 giorni** (di solito 3). Scade in un momento a caso
fino a 12 ore prima o dopo, così la scadenza non rivela quando hai scritto. Con 1 giorno sono fino a 6 ore
prima o dopo: in tutto da 18 a 30 ore.

### Che cosa vogliono dire gli stati

| Stato | Significato |
|---|---|
| In attesa | nessun altro dispositivo l'ha ancora preso |
| In viaggio · preso da N | almeno un altro dispositivo l'ha preso; non vuol dire che sia arrivato |
| Consegnato | è arrivato sul dispositivo dell'altra persona; non vuol dire che sia stato visto o letto |
| Scaduto | il tempo è finito senza conferma; può essere arrivato lo stesso |
| Annullato | hai annullato l'invio; può essere già arrivato |

**Conferme di consegna.** Quando un messaggio arriva, il dispositivo di chi lo riceve aspetta da 10 a 60
minuti e poi manda una conferma. La conferma deve tornare fino a te, anche passando da altri dispositivi:
possono volerci ore o giorni, come per il messaggio. Chi riceve può spegnere le conferme in **Rete**: i
messaggi gli arrivano lo stesso, ma chi li ha scritti vede «In viaggio» e poi «Scaduto».

**Annulla l'invio** chiede ai dispositivi che portano il messaggio di scartarlo. Ognuno lo fa quando lo
viene a sapere, quindi non è una garanzia. **Elimina** cancella solo sul tuo dispositivo.

## Che cosa succede in tasca

- **Android:** con «Partecipa alla rete» e «Continua in secondo piano» accesi, DropNet lavora anche a
  schermo spento e mostra una notifica fissa. Con «Riparti con il telefono» ricomincia da sola dopo un
  riavvio. Non è provato quanto i diversi telefoni lo permettano.
- **iPhone e iPad:** quando l'app non è sullo schermo, i telefoni Android e i computer non possono trovare
  l'iPhone via Bluetooth; possono farlo solo altri dispositivi Apple. L'iPhone continua a cercare tutti, ma
  meno spesso. Non contare che succeda qualcosa con l'app chiusa. Se puoi, tienila aperta quando sei tra le
  persone.
- **Computer:** il programma partecipa finché resta acceso. Su Linux e Raspberry Pi il Bluetooth funziona nei
  due sensi. Su Windows e Mac il programma trova i dispositivi vicini via Bluetooth, ma nessun dispositivo
  può trovare il computer. Quindi due computer con Windows o macOS non si incontrano mai via Bluetooth: solo
  sulla rete locale.

Un nuovo messaggio ti avvisa senza mostrare testo né nome di chi scrive.

## Portare messaggi con un file

Un file `.dropnet` contiene solo messaggi cifrati e conferme, anche quelli di altri.

1. In **Rete** scegli **Esporta un file**.
2. Spostalo con una chiavetta, una scheda di memoria o come preferisci.
3. Sull'altro dispositivo scegli **Importa un file**.

Importare un file è come incontrare un vicino. Chi riceve il file non può leggere i messaggi non suoi.

## Un computer sempre acceso come cassetta delle lettere

Un computer o un Raspberry Pi in un posto dove passa gente può ricevere messaggi e conservarli finché
passa qualcuno che li porta avanti, fino alla scadenza.

Può funzionare **senza identità**. Allora conserva e porta soltanto i messaggi cifrati degli altri: non li
può leggere, non ha un codice suo, quindi non scrive e nessuno può scrivergli. Come prepararlo è spiegato
nella [sua guida](../node/README.md).

Non è un server: non sa chi scrive a chi, e le persone non devono fare nulla oltre a passare vicino.

## Risparmiare batteria

Quanto consuma DropNet non è stato misurato. Puoi:
- spegnere «Partecipa alla rete» in **Rete** quando non serve. Mentre è spenta non parte e non arriva nulla; ciò
  che scrivi aspetta che tu la riaccenda;
- su Android, spegnere «Continua in secondo piano»: DropNet partecipa solo mentre la usi.

## Telefono perso o cambiato

DropNet non ha copie di sicurezza e non sposta identità o conversazioni su un altro dispositivo.

- **Telefono nuovo:** hai un codice nuovo. Ogni contatto lo deve aggiungere e verificare di nuovo.
- **Telefono perso:** chi lo sblocca può leggere i messaggi e scrivere a tuo nome. Non si può cancellare da
  lontano. Avvisa i tuoi contatti, per un'altra via, di rimuovere quel contatto.
- **Prima di dare via un dispositivo, o di togliere l'app:** in **Rete** scegli **Cancella tutto**. Togliere
  l'app non basta: su iPhone e iPad le chiavi possono restare nel sistema. Le copie già partite restano sugli
  altri dispositivi fino alla scadenza.
- **Computer:** non copiare la cartella dei dati altrove. Contiene le chiavi: chi ha la copia può leggere i
  messaggi. Rimettere una copia vecchia fa anche perdere messaggi scritti per le chiavi più recenti.

## Problemi comuni

| Problema | Che cosa controllare |
|---|---|
| Resta «In attesa» | partecipazione accesa? Bluetooth acceso? permessi dati? c'è un altro dispositivo vicino, con DropNet aperta? |
| Resta «In viaggio» | è normale: deve ancora passare da qualcuno che incontra chi lo aspetta, e poi deve tornare la conferma |
| «Scaduto» ma era arrivato | la conferma si è persa, oppure chi ha ricevuto le ha spente |
| Non posso scrivere | il contatto non è verificato |
| Non vedo i messaggi di una persona | il suo codice è tra i tuoi contatti verificati? In **Rete** guarda se ci sono messaggi trattenuti |
| Avviso sull'orologio | alcuni dispositivi vicini hanno un'ora diversa: se quella del tuo è giusta, non cambiare nulla |
| Android vecchio non trova nessuno | fino ad Android 11 il sistema vuole la posizione accesa per cercare via Bluetooth; DropNet non legge dove sei |
| Le chiavi non si leggono | riavvia il dispositivo; non disinstallare l'app |

Se qualcosa non va, puoi aiutare con il [rapporto di prova](../TESTING.md): lo leggi e decidi tu se
condividerlo.
