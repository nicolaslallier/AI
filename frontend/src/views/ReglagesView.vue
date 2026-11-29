<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { changerTheme, lireTheme, type ThemeActuel } from '../api'

const themes = [
  { nom: 'clair', couleur: '#ffffff', label: 'Clair' },
  { nom: 'sombre', couleur: '#1a1a2e', label: 'Sombre' },
  { nom: 'high-contrast', couleur: '#000000', label: 'High contrast' },
  { nom: 'ocean', couleur: '#006994', label: 'Océan' },
] as const

const themeActuel = ref<ThemeActuel | null>(null)
const erreur = ref('')

async function charger() {
  try {
    themeActuel.value = await lireTheme()
  } catch (e) {
    erreur.value = (e as Error).message
  }
}

async function appliquer(nom: string) {
  erreur.value = ''
  try {
    const resultat = await changerTheme(nom)
    themeActuel.value = resultat
  } catch (e) {
    const err = e as Error & { status?: number }
    if (err.status === 403) {
      erreur.value = 'Accès non autorisé'
    } else {
      erreur.value = `Erreur réseau : ${err.message}`
    }
  }
}

onMounted(charger)
</script>

<template>
  <p class="erreur">{{ erreur }}</p>
  <div v-for="theme in themes" :key="theme.nom" class="carte">
    <div class="apercu" :style="{ backgroundColor: theme.couleur }"></div>
    <h2>{{ theme.label }}</h2>
    <button @click="appliquer(theme.nom)">Appliquer</button>
    <span v-if="themeActuel?.nom === theme.nom" class="badge">Actif</span>
  </div>
</template>
