# Technical Program Proof

Este repositorio contiene dos scripts de Python diseñados para resolver problemas específicos de procesamiento de datos: un analizador de frecuencias de palabras y un limpiador de catálogos de servicios de streaming.

## Requisitos Previos

- Python 3.x
- `pandas` (requerido para el script de limpieza de streaming)

Puedes instalar las dependencias necesarias ejecutando:
```bash
pip install pandas
```

---

## 1. Analizador de Frecuencia de Palabras (`word_frequency.py`)

Este script lee un archivo de texto y muestra en consola las 10 palabras que más se repiten.
- **Características:** No distingue entre mayúsculas y minúsculas (case-insensitive), ignora los signos de puntuación y caracteres especiales, contando únicamente tokens alfabéticos.

### ¿Cómo utilizarlo?

Ejecuta el script desde la terminal pasando la ruta del archivo de texto que deseas analizar como argumento:

```bash
python word_frequency.py <ruta_al_archivo.txt>
```

**Ejemplo:**
```bash
python word_frequency.py palabras.txt
```

---

## 2. Limpiador de Catálogo de Streaming (`main.py`)

Este script procesa y limpia un archivo CSV corrupto o con datos sucios de episodios de series de televisión. 

- **Características:** 
  - Normaliza campos (como nombres de series, episodios y fechas).
  - Descarta registros que no se pueden recuperar o carecen de información clave.
  - Elimina episodios duplicados utilizando un algoritmo de **Union-Find** (Disjoint Set Union).
- **Resultados:** Al finalizar su ejecución, el script genera dos archivos:
  1. `episodes_clean.csv`: El catálogo normalizado y sin datos duplicados.
  2. `report.md`: Un reporte detallado de calidad de los datos con métricas sobre qué se corrigió, descartó y unificó.

### ¿Cómo utilizarlo?

Ejecuta el script desde la terminal. Puedes pasar el nombre de tu archivo CSV como argumento. Si no le pasas un argumento, el script buscará por defecto un archivo llamado `dataset.csv` en la misma carpeta.

```bash
python main.py [ruta_al_archivo_csv]
```

**Ejemplos:**
```bash
# Busca y procesa automáticamente 'dataset.csv'
python main.py

# Procesa un archivo específico
python main.py mi_catalogo.csv
```
