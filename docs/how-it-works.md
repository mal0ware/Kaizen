# How Kaizen works

Kaizen is one core with several ways to talk to it. The core holds the reasoning, the memory and the learned traits. The terminal, Discord and a web page on your machine are thin clients of it.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/daemon-dark.svg">
  <img src="../assets/daemon-light.svg" alt="The terminal, the Discord bot and the web page attach over HTTP to one daemon. The daemon holds one memory, one set of traits, one approval queue and one owner conversation. A server channel gets its own conversation and recalls nothing about anyone." width="100%">
</picture>

Run `python -m kaizen serve` and the surfaces share one memory, one set of traits and one approval queue. Say something in the terminal, then ask about it in a Discord DM, and the recent turns are there. Each surface also runs on its own when no daemon is up. In that case each process keeps its own conversations, so run the daemon if you use more than one.

## One turn

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../assets/flow-dark.svg">
  <img src="../assets/flow-light.svg" alt="Two lanes. Top lane, one turn: you write on the terminal, Discord or the web page. Likely credentials are redacted. The router picks a local, cheap or frontier model. A code check compares claims about you with stored facts. Then the reply goes out. Bottom lane, learning in the background: the scribe saves facts to memory and the curator turns stated preferences into proposals. Proposals wait in a queue until you approve them, and only then do they become traits and skills that reach the prompt." width="100%">
</picture>

1. A message arrives from a surface. Likely credentials are redacted before the message is stored or sent to a model.
2. The context for the turn is built from the recent turns, the facts recalled for the speaker, the traits you approved and, with world awareness on, a "Coming up" line.
3. The router scores how hard the message is and picks a tier: a local model through Ollama, a cheap Anthropic model, or a frontier model. With the `router` extra a small classifier on the CPU does the scoring. Without it, keyword rules do, and rules for high-stakes topics always send the message to the frontier. A daily spend cap can keep the turn on the local tier. If a provider fails, the turn falls back to another tier and the reply says so.
4. The model answers. It can call tools, and a call to a tool it does not have is refused and logged.
5. What the reply says about the speaker ("your favourite colour is blue") is checked in code against what they told Kaizen. A match gets a note citing when they said it. A conflict gets a note with what they said. Nothing is checked in a server channel, because citing a private fact there would leak it.
6. The reply goes out.

## Learning in the background

After a turn, two background jobs look at the conversation.

- The scribe extracts facts from the speaker's messages and files them under that person. Something said about someone who is not there is stored as the speaker's view of them.
- The curator turns stated preferences into proposals: an instinct with a confidence and a reason. Proposals are saved, so they survive a restart.

A proposal changes nothing until you run `/approve <id>`. Asked to approve its own trait, the agent only proposes. Text injected through a tool result cannot propose or approve. A preference you already approved or rejected is not proposed again.

With `KAIZEN_TRIAL_PROPOSALS=true` and a real local model, each proposal is also tested first. Kaizen runs five fixed questions with and without the trait and scores the replies with small programs, so the model never grades itself. A trait that does not help, or that makes an approved trait score worse, is held back and listed under `/held`. [Evals](evals.md#measured-proposals) has the numbers.

## Who it remembers

Every message is tied to an account (the surface plus a platform id) and that account's entity. Facts are filed under the speaker, and recall is limited to the speaker's own facts. Two Discord users with the same display name stay two people. In a server channel Kaizen recalls nothing it has learned about anyone, though traits you approved still apply. [Status](status.md) describes the identity graph in full, including what is not built.

## Going further

- [Architecture](architecture.md) is the whole design, including parts that are not built.
- [Decisions](decisions/) holds one record per settled choice.
- [Trust model](security/trust-model.md) says what the approval gate covers.
