---
description: PowerShell 5.1 scripts need UTF-8 with BOM when they contain non-ASCII text
globs: ["**/*.ps1"]
---
Save `.ps1` files that contain non-ASCII text as UTF-8 with BOM; PowerShell 5.1 misreads them otherwise. Chain commands with `;` or `if ($?) { ... }`, not `&&`.
