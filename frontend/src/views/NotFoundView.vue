<template>
  <section class="card">
    <h1>{{ $t('views.notFound.title') }}</h1>
    <p>{{ $t('views.notFound.text') }}</p>
    <RouterLink
      class="home"
      to="/"
    >
      {{ $t('views.notFound.home') }}
    </RouterLink>
  </section>
</template>

<style scoped>
.home {
  color: var(--color-primary-text);
}
</style>
