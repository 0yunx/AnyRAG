# Design

Extend the existing `HealthService` probe contract through composition. Reindex jobs are SQL
state machines with an admin-created job, bounded worker, and per-document graph indexing. Routes
return DTOs and never construct providers.
