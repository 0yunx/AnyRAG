# Frontend Hook Guidelines

TanStack Query owns remote cache and mutations. React Router owns page URL state. `useState` owns short-lived form, tab, and selection state.

Prefer direct `useQuery`/`useMutation` use in one feature. Add a custom hook only when the same query policy or derived behavior is reused; never wrap a hook solely to rename it. Mutation success invalidates the narrow owning key such as `["documents"]`.
