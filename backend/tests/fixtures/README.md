# Client protocol fixture

`client-2.38.11-core.pb` is a FileDescriptorSet extracted from the installed game's
`Assembly-CSharp.dll`, not generated from this project's protocol definitions.

Client: 2.38.11. Extraction: 2026-11-15.
Assembly SHA-256: `35D67A3F7C420D8975A49A84AB08B35FF055E91CCAEC20C797D9E5EB7C4AFE50`.
It contains only selected protocol definitions and their dependencies, without
account data, credentials or captured traffic.

`client-2.38.11-inventory.pb` is a separate dependency closure of 28 types copied
from the independently extracted `current-client-protocol.pb`. It covers inventory
queries, lock requests/responses and equipment dismantling. It is not compiled
from the project's `.proto` and contains no account records.

`client-2.38.11-login.pb` independently retains the LoginUserRequest/LoginUserResponse
dependency closure (28 types). It tests response fields that the old
PlatformLoginResponse mapping silently discarded.
