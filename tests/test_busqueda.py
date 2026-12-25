import re
import sqlite3
from pathlib import Path

from ley_energia import indice
from ley_energia.busqueda import Buscador, Filtros


def test_articulo_exacto_primero(buscador: Buscador) -> None:
    r = buscador.buscar("artículo 8 LSE", k=5)
    assert (r[0].doc["id"], r[0].clave) == ("lse", "8")
    assert not any(x.doc["id"] == "lse" and x.clave == "80" for x in r)


def test_sigla_de_reglamento(buscador: Buscador) -> None:
    assert buscador.detectar_documentos("Reglamento de la LSH artículo 116") == ["reg-lsh"]


def test_nombre_mas_largo_gana(buscador: Buscador) -> None:
    assert buscador.detectar_documentos("Reglamento de la Ley del Sector Eléctrico") == ["reg-lse"]


def test_sin_abrogados_por_omision(buscador: Buscador) -> None:
    r = buscador.buscar("permisos de generación de energía eléctrica", k=10)
    assert all(x.doc["abrogada_desde"] is None for x in r)


def test_abrogada_nombrada_se_incluye(buscador: Buscador) -> None:
    r = buscador.buscar("artículo 17 LIE", k=3)
    assert (r[0].doc["id"], r[0].clave) == ("lie", "17")


def test_regimen_temporal(buscador: Buscador) -> None:
    r = buscador.buscar("permisos de generación", k=10, filtros=Filtros(fecha="2020-01-01"))
    ids = {x.doc["id"] for x in r}
    assert "lie" in ids and "lse" not in ids


def test_resultado_trae_cita_y_vigencia(buscador: Buscador) -> None:
    d = buscador.buscar("artículo 30 LSE", k=1)[0].a_dict()
    assert d["cita"] == "LSE, artículo 30"
    assert d["vigente"] is True and d["url_oficial"].startswith("https://")


def test_leer_articulo_y_linaje(buscador: Buscador) -> None:
    partes = buscador.articulo("LSE", "30")
    assert partes and "autoconsumo" in partes[0].texto.lower()
    lin = buscador.linaje("LIE")
    assert lin["sustituido_por"][0]["id"] == "lse"
    assert {d["id"] for d in buscador.linaje("lse")["sustituye_a"]} == {"lie"}


def test_consulta_vacia(buscador: Buscador) -> None:
    assert buscador.buscar("   ") == []


import pytest  # noqa: E402


def test_leer_disposicion_y_variantes(buscador: Buscador) -> None:
    assert buscador.articulo("dacg-cne-autoconsumo", "1.2")[0].clave == "1.2"
    assert buscador.articulo("RLSE", "1.2") == []
    assert buscador.articulo("LSE", "artículo 30")[0].clave == "30"
    assert buscador.articulo("LIE", "segundo transitorio")[0].clave == "transitorio segundo"


def test_filtros_invalidos_fallan_en_voz_alta() -> None:
    with pytest.raises(ValueError, match="fecha"):
        Filtros(fecha="2025-3-1")
    with pytest.raises(ValueError, match="fecha"):
        Filtros(fecha="01/03/2025")
    with pytest.raises(ValueError, match="tipo"):
        Filtros(tipo="norma")
    assert Filtros(tipo="Ley").tipo == "ley"


def test_filtro_estrecho_no_se_queda_sin_candidatos(buscador: Buscador) -> None:
    r = buscador.buscar(
        "energía eléctrica", k=5, filtros=Filtros(tipo="reglamento", fecha="2015-01-01")
    )
    assert r and {x.doc["id"] for x in r} == {"reg-lih"}


def test_detecta_nombres_comunes_y_texto_nfd(buscador: Buscador) -> None:
    import unicodedata

    assert buscador.detectar_documentos("artículo 2 de la Ley de la CNE") == ["lcne"]
    assert buscador.detectar_documentos("reglamento de la Ley de la CFE") == ["reg-lepecfe"]
    nfd = unicodedata.normalize("NFD", "Regulación según el Reglamento de la LSE")
    assert buscador.detectar_documentos(nfd) == ["reg-lse"]


def test_transitorios_con_cita_unica(buscador: Buscador) -> None:
    """Cada clave de un documento es una sola unidad (sus partes comparten etiqueta base)."""
    unidades: dict[tuple[str, str], set[str]] = {}
    for doc_id, clave, etiqueta in buscador.con.execute(
        "SELECT doc_id, clave, etiqueta FROM fragmentos WHERE clave IS NOT NULL"
    ):
        unidades.setdefault((doc_id, clave), set()).add(etiqueta.split(" (parte")[0])
    assert [k for k, v in unidades.items() if len(v) > 1] == []


def test_fecha_no_devuelve_decretos_posteriores(buscador: Buscador) -> None:
    """La LIE regía en 2020, pero no los transitorios de sus reformas de 2021 y 2025."""
    consultas = ["autoabastecimiento", "Ley del Sector Eléctrico", "transitorio cuarto LIE"]
    for consulta in consultas:
        r = buscador.buscar(consulta, k=20, filtros=Filtros(fecha="2020-01-01"))
        assert r and any(x.doc["id"] == "lie" for x in r), consulta
        tardios = [x.cita for x in r if "2021" in x.etiqueta or "2025" in x.etiqueta]
        assert tardios == [], consulta
        assert not any("Empresa Pública del Estado" in x.etiqueta for x in r), consulta


def test_reforma_aparece_desde_que_entra_en_vigor(buscador: Buscador) -> None:
    def esta(fecha: str) -> bool:
        r = buscador.buscar("transitorio cuarto LIE", k=20, filtros=Filtros(fecha=fecha))
        s = buscador.buscar("autoabastecimiento LIE", k=20, filtros=Filtros(fecha=fecha))
        return any(x.clave == "transitorio cuarto (dof 2021-03-09)" for x in r + s)

    assert not esta("2021-03-09")  # publicado ese día; entró en vigor al siguiente
    assert esta("2021-03-10")


def test_sin_fecha_las_reformas_siguen_apareciendo(buscador: Buscador) -> None:
    r = buscador.buscar("autoabastecimiento LIE", k=20)
    assert any("2021" in x.etiqueta for x in r)


def test_todo_decreto_posterior_tiene_fecha_coherente(buscador: Buscador) -> None:
    """Ningún fragmento de un decreto de reforma se queda sin fecha ni la tiene anterior al DOF."""
    filas = buscador.con.execute(
        "SELECT f.doc_id, f.clave, f.etiqueta, f.desde, d.fecha_pub FROM fragmentos f "
        "JOIN documentos d ON d.id = f.doc_id"
    ).fetchall()
    assert sum(1 for r in filas if r["desde"]) > 300
    for r in filas:
        dof = re.search(r"\(dof (\d{4}-\d{2}-\d{2})\)", r["clave"] or "")
        if dof:
            assert r["desde"] and r["desde"] >= dof.group(1) > r["fecha_pub"], tuple(r)
        if r["desde"]:
            assert r["desde"] > r["fecha_pub"], tuple(r)
        elif r["clave"] is None:
            assert not r["etiqueta"].startswith(("DECRETO por", "SENTENCIA")), tuple(r)


def test_indice_de_otra_version_pide_reindexar(tmp_path: Path) -> None:
    viejo = tmp_path / "viejo.sqlite"
    con = sqlite3.connect(viejo)
    con.execute("CREATE TABLE meta (clave TEXT PRIMARY KEY, valor TEXT NOT NULL)")
    con.execute("INSERT INTO meta VALUES ('version', '1')")
    con.commit()
    con.close()
    with pytest.raises(FileNotFoundError, match="indexar"):
        indice.abrir(viejo)
