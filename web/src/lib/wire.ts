// The bodies of the server's requests and answers, made from its openapi.json (`pnpm wire`).
import type { components } from './wire.gen'

type Schemas = components['schemas']
/** `Wire<'AlarmOut'>`: the server's class of that name. */
export type Wire<Name extends keyof Schemas> = Schemas[Name]
