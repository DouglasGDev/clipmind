# CLAUDE.md

As instruções do repositório ficam em [AGENTS.md](AGENTS.md) — leia-o antes de
mexer. Ele diz onde está cada camada, quais são as duas portas de render, os
comandos que rodam e os gates que precisam ficar verdes.

Skills do projeto: fonte em `skills/`, cópias lidas por este agente em
`.claude/skills/`. Depois de editar uma skill, rode
`python -m engine.skills_install` para atualizar a cópia instalada e reinicie a
sessão — o Claude Code carrega as skills na inicialização.
