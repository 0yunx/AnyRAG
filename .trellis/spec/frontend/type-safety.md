# Frontend Type Safety

`src/frontend/src/api/schemas.ts` is the sole network decoder. `client.ts` parses every successful payload with Zod and maps failures through the standard `{error:{code,message}}` envelope to `ApiError`.

```ts
const data = schema.parse(await response.json())
```

Components consume inferred DTOs. Do not use `any`, blind `as` assertions, or repeat raw field extraction in features. When FastAPI changes a field, update the owning Zod schema and its client test in the same change.
