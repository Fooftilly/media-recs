<script>
const names = new Intl.DisplayNames(['en'], { type: 'language' })
// Suggest ISO 639-1 languages and common variants. The field also accepts
// arbitrary provider codes and language labels supported by the existing API.
const languages =
  `aa ab ae af ak am an ar as av ay az ba be bg bh bi bm bn bo br bs ca ce ch co cr cs cu cv cy
da de dv dz ee el en eo es et eu fa ff fi fj fo fr fy ga gd gl gn gu gv ha he hi ho hr ht hu hy hz
ia id ie ig ii ik io is it iu ja jv ka kg ki kj kk kl km kn ko kr ks ku kv kw ky la lb lg li ln lo lt lu lv
mg mh mi mk ml mn mr ms mt my na nb nd ne ng nl nn no nr nv ny oc oj om or os pa pi pl ps pt qu
rm rn ro ru rw sa sc sd se sg si sk sl sm sn so sq sr ss st su sv sw ta te tg th ti tk tl tn to tr ts tt tw ty
ug uk ur uz ve vi vo wa wo xh yi yo za zh zu
en-GB en-US es-ES es-MX fr-CA pt-BR pt-PT sr-Latn sr-Cyrl zh-Hans zh-Hant`
    .split(/\s+/)
    .map((code) => ({ code, label: names.of(code) }))
    .sort((a, b) => a.label.localeCompare(b.label, 'en'))
</script>
<script setup>
import { computed, ref, useId, watch } from 'vue'
const value = defineModel()
const id = useId()
const open = ref(false)
const active = ref(-1)
const input = ref()
const matches = computed(() => {
  const term = (value.value || '').trim().toLowerCase().replaceAll('_', '-')
  if (!open.value || !term) return []
  const exact = [],
    rest = []
  for (const language of languages) {
    const code = language.code.toLowerCase()
    const label = language.label.toLowerCase()
    if (code === term || label === term) exact.push(language)
    else if (code.startsWith(term) || label.includes(term)) rest.push(language)
  }
  return [...exact, ...rest].slice(0, 8)
})
watch(
  matches,
  () => {
    active.value = -1
  },
  { flush: 'sync' },
)
function choose(language) {
  value.value = language.code
  input.value.focus()
  open.value = false
}
function navigate(event) {
  if (event.isComposing) return
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    open.value = true
    const n = matches.value.length
    if (!n) return
    active.value =
      event.key === 'ArrowDown'
        ? (active.value + 1) % n
        : active.value <= 0
          ? n - 1
          : active.value - 1
  } else if (event.key === 'Enter' && matches.value[active.value])
    choose(matches.value[active.value])
  else if (event.key === 'Escape' && open.value) open.value = false
  else return
  event.preventDefault()
  event.stopPropagation()
}
</script>
<template>
  <div
    class="language"
    @focusout="!$event.currentTarget.contains($event.relatedTarget) && (open = false)"
  >
    <label :for="id">Language code</label>
    <input
      ref="input"
      :id="id"
      v-model.trim="value"
      role="combobox"
      maxlength="64"
      autocomplete="off"
      placeholder="English, en or en-GB"
      aria-autocomplete="list"
      :aria-expanded="!!matches.length"
      :aria-controls="id + '-list'"
      :aria-activedescendant="active >= 0 ? id + '-' + active : undefined"
      @input="open = true"
      @focus="open = true"
      @click="open = true"
      @keydown="navigate"
    />
    <div v-show="matches.length" :id="id + '-list'" role="listbox" aria-label="Matching languages">
      <button
        v-for="(language, index) in matches"
        :id="id + '-' + index"
        :key="language.code"
        type="button"
        role="option"
        tabindex="-1"
        :aria-selected="active === index"
        @mousedown.prevent
        @click="choose(language)"
      >
        {{ language.label }} · {{ language.code }}
      </button>
    </div>
  </div>
</template>
<style scoped>
.language {
  position: relative;
  min-width: 0;
}
[role='listbox'] {
  position: absolute;
  z-index: 2;
  width: 100%;
  background: var(--paper);
  padding: 4px;
  border: 1px solid var(--line);
  border-radius: 10px;
  box-shadow: 0 5px 20px #11131a24;
}
button {
  width: 100%;
  text-align: left;
  justify-content: flex-start;
  border-radius: 6px;
  background: var(--paper);
}
button:hover,
button[aria-selected='true'] {
  background: var(--selected);
  color: var(--on-selected);
}
</style>
