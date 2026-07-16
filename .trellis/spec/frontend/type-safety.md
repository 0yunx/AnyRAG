# Frontend Type Safety

No TypeScript setup exists. The HTTP API is nevertheless the client contract: request bodies, successful responses, and the error object in ../backend/error-handling.md must be documented and versioned before integration.

When TypeScript is selected, document where generated/handwritten API types live and how runtime validation occurs at the network boundary. Do not use any or blind assertions to bypass an incomplete API contract.
