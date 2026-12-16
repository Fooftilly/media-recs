<script setup>
defineProps({ record: { type: Object, required: true } })
</script>
<template>
  <div class="book-data">
    <strong>{{ record.title }}</strong>
    <p v-if="record.authors?.length">{{ record.authors.join(', ') }}</p>
    <p>
      {{
        [
          record.edition_id ? 'Edition' : 'Work',
          record.year,
          record.publisher,
          record.languages?.join(', '),
          record.isbn && 'ISBN ' + record.isbn,
        ]
          .filter(Boolean)
          .join(' · ')
      }}
    </p>
    <details v-if="record.description">
      <summary>Book description</summary>
      <p>{{ record.description }}</p>
    </details>
    <small
      >Open Library ·
      <a
        :href="'https://openlibrary.org/works/' + record.work_id"
        target="_blank"
        rel="noreferrer"
        >{{ record.work_id }}</a
      >
      <template v-if="record.edition_id">
        ·
        <a
          :href="'https://openlibrary.org/books/' + record.edition_id"
          target="_blank"
          rel="noreferrer"
          >{{ record.edition_id }}</a
        ></template
      >
      {{ record.cover_id ? ' · Cover available' : '' }}
    </small>
  </div>
</template>
<style scoped>
.book-data {
  overflow-wrap: anywhere;
  margin: 10px 0;
}
.book-data p {
  margin: 4px 0;
}
</style>
