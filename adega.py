import os
import sqlite3
from contextlib import closing
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
import sys
from rich.console import Console
from rich.markup import escape
from rich.table import Table

def path_recurso(name_archive:str) -> str:
    if hasattr(name_archive, "_MEIPASS"):
        return os.path.join(sys._MEIPASS, name_archive)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), name_archive)

def resolver_caminho_db() -> str:
  env_db = os.environ.get("ADEGA_DB","data/adega.db")
  if env_db:
    pasta = os.path.dirname(os.path.abspath(env_db))
    os.makedirs(pasta, exist_ok=True)
    return env_db

  if getattr(sys, "frozen", False):
    pasta_base = os.path.dirname(sys.executable)
  else:
    pasta_base = os.path.dirname(os.path.abspath(__file__))

  pasta_data = os.path.join(pasta_base, "data")
  os.makedirs(pasta_data, exist_ok=True)

  return os.path.join(pasta_data, "database.db")

DB_PATH = resolver_caminho_db()
SCHEMA_VERSION = 2
DEFAULT_MIN_STOCK = 5

PAYMENT_METHODS = {
    "1": "Dinheiro",
    "2": "Pix",
    "3": "Cartao de debito",
    "4": "Cartao de credito",
}

PRODUCT_COLUMNS = "id, code, name, price_cents, unit_price_cents, quantity, min_stock"

console = Console()


def clear():
    os.system("cls" if os.name == "nt" else "clear")


def fmt_money(cents: int) -> str:
    texto = f"{cents / 100:,.2f}"
    texto = texto.replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {texto}"


def parse_money(text: str) -> int | None:
    try:
        value = Decimal(text.strip().replace("R$", "").replace(",", "."))
    except Exception:
        return None
    if not value.is_finite() or value < 0:
        return None
    return int((value * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def ask_text(prompt: str) -> str:
    while True:
        value = input(prompt).strip()
        if value:
            return value
        print("Campo obrigatorio.")


def ask_int(
        prompt: str,
        minimum: int | None = None,
        maximum: int | None = None,
        default: int | None = None,
        allow_blank: bool = False,
) -> int | None:
    while True:
        raw = input(prompt).strip()
        if not raw:
            if default is not None:
                return default
            if allow_blank:
                return None
            print("Campo obrigatorio.")
            continue
        try:
            value = int(raw)
        except ValueError:
            print("Digite um numero inteiro.")
            continue
        if minimum is not None and value < minimum:
            print(f"O valor minimo e {minimum}.")
            continue
        if maximum is not None and value > maximum:
            print(f"O valor maximo e {maximum}.")
            continue
        return value


def ask_money(prompt: str, allow_blank: bool = False) -> int | None:
    while True:
        raw = input(prompt).strip()
        if not raw and allow_blank:
            return None
        cents = parse_money(raw)
        if cents is None:
            print("Valor invalido. Exemplo: 12,50")
            continue
        return cents


def ask_yes_no(prompt: str) -> bool:
    while True:
        answer = input(f"{prompt} (s/n): ").strip().lower()
        if answer in ("s", "sim", "y", "yes", "1", "true", "t"):
            return True
        if answer in ("n", "nao", "no", "0", "false", "f"):
            return False
        print("Responda com s ou n.")


def ask_date(prompt: str) -> str:
    while True:
        raw = input(prompt).strip()
        if not raw:
            return date.today().isoformat()
        for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
            try:
                return datetime.strptime(raw, fmt).date().isoformat()
            except ValueError:
                pass
        print("Data invalida. Use AAAA-MM-DD ou DD/MM/AAAA.")


SCHEMA = """
CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    code TEXT NOT NULL UNIQUE,
    price_cents INTEGER NOT NULL CHECK(price_cents >= 0),
    unit_price_cents INTEGER CHECK(unit_price_cents IS NULL OR unit_price_cents >= 0),
    quantity INTEGER NOT NULL CHECK(quantity >= 0),
    min_stock INTEGER NOT NULL DEFAULT 5 CHECK(min_stock >= 0)
);

CREATE TABLE IF NOT EXISTS sales (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    total_cents INTEGER NOT NULL CHECK(total_cents >= 0),
    payment_method TEXT NOT NULL,
    paid_cents INTEGER NOT NULL CHECK(paid_cents >= 0),
    change_cents INTEGER NOT NULL CHECK(change_cents >= 0)
);

CREATE TABLE IF NOT EXISTS sale_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_id INTEGER NOT NULL REFERENCES sales(id) ON DELETE CASCADE,
    product_id INTEGER REFERENCES products(id) ON DELETE SET NULL,
    product_code TEXT NOT NULL,
    product_name TEXT NOT NULL,
    unit_price_cents INTEGER NOT NULL,
    quantity INTEGER NOT NULL CHECK(quantity > 0),
    subtotal_cents INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sales_created_at ON sales(created_at);
CREATE INDEX IF NOT EXISTS idx_sale_items_sale_id ON sale_items(sale_id);
"""


def migrate(con: sqlite3.Connection):
    version = con.execute("PRAGMA user_version").fetchone()[0]
    if version >= SCHEMA_VERSION:
        return

    columns = [row[1] for row in con.execute("PRAGMA table_info(products)")]
    legacy = "price" in columns

    if legacy:
        backup_path = f"{DB_PATH}.bak"
        with closing(sqlite3.connect(backup_path)) as backup:
            con.backup(backup)
        print(f"Banco antigo detectado. Backup salvo em '{backup_path}'.")
        con.execute("ALTER TABLE products RENAME TO products_legacy")

    con.executescript(SCHEMA)

    if legacy:
        con.execute(
            """
            INSERT INTO products (id, name, code, price_cents, unit_price_cents, quantity)
            SELECT id, name, code,
                   MAX(CAST(ROUND(price * 100) AS INTEGER), 0),
                   CASE WHEN price_unit IS NULL THEN NULL
                        ELSE MAX(CAST(ROUND(price_unit * 100) AS INTEGER), 0) END,
                   MAX(quantity, 0)
            FROM products_legacy
            """
        )
        con.execute("DROP TABLE products_legacy")

    con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    con.commit()


def products_table(rows, title: str = "Tabela produtos") -> Table:
    table = Table(show_header=True, header_style="bold green", title=title)
    colunas = [
        ("ID", "center"),
        ("Codigo de barras", "left"),
        ("Nome", "left"),
        ("Preco", "right"),
        ("Preco unitario", "right"),
        ("Quantidade", "right"),
        ("Valor Total", "right"),
    ]
    for nome, alinhamento in colunas:
        table.add_column(nome, no_wrap=True, justify=alinhamento)

    for id_prod, cod, nome, preco, preco_un, qtd, estoque_min in rows:
        qtd_txt = f"[bold red]{qtd}[/]" if qtd <= estoque_min else str(qtd)
        table.add_row(
            str(id_prod),
            escape(cod),
            escape(nome),
            fmt_money(preco),
            fmt_money(preco_un) if preco_un is not None else "-",
            qtd_txt,
            fmt_money(preco * qtd),
        )
    return table


def print_cart(cart: list[dict]):
    table = Table(title="Carrinho de Compras", header_style="bold cyan")
    table.add_column("Codigo", no_wrap=True)
    table.add_column("Produto", no_wrap=True)
    table.add_column("Preco Un.", justify="right")
    table.add_column("Qtd", justify="right")
    table.add_column("Subtotal", justify="right")

    for item in cart:
        table.add_row(
            escape(item["code"]),
            escape(item["name"]),
            fmt_money(item["price"]),
            str(item["qtd"]),
            fmt_money(item["subtotal"]),
        )

    table.add_section()
    total = sum(item["subtotal"] for item in cart)
    table.add_row("", "TOTAL", "", "", f"[bold green]{fmt_money(total)}[/]")
    console.print(table)


def fetch_product_by_id(con: sqlite3.Connection, product_id: int):
    return con.execute(
        f"SELECT {PRODUCT_COLUMNS} FROM products WHERE id = ?", (product_id,)
    ).fetchone()


def insert_many_products(con: sqlite3.Connection):
    clear()
    while True:
        print("-- Novo produto (0 no codigo para voltar) --")
        code = input("codigo de barras: ").strip()
        if code == "0":
            break
        if not code:
            continue

        if con.execute("SELECT 1 FROM products WHERE code = ?", (code,)).fetchone():
            print(f"Codigo de barras ja existe '{code}'. Tente outro.")
            continue

        name = ask_text("nome: ")
        price = ask_money("preco: ")
        price_unit = None
        if ask_yes_no("Tambem e vendido por unidade avulsa?"):
            price_unit = ask_money("preco unidade: ")
        quantity = ask_int("quantidade: ", minimum=0)
        min_stock = ask_int(
            f"estoque minimo para alerta [{DEFAULT_MIN_STOCK}]: ",
            minimum=0,
            default=DEFAULT_MIN_STOCK,
        )

        try:
            cur = con.execute(
                "INSERT INTO products (code, name, price_cents, unit_price_cents, quantity, min_stock)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (code, name, price, price_unit, quantity, min_stock),
            )
            con.commit()
            print(f"Salvo. ID: {cur.lastrowid}\n")
        except sqlite3.IntegrityError:
            con.rollback()
            print("Erro: codigo duplicado ou valores invalidos.\n")


def bip(con: sqlite3.Connection):
    clear()
    while True:
        code = input("codigo (0 para sair): ").strip()
        if code == "0":
            break
        if not code:
            continue

        row = con.execute(
            f"SELECT {PRODUCT_COLUMNS} FROM products WHERE code = ?", (code,)
        ).fetchone()
        if row:
            console.print(products_table([row]))
        else:
            print(f"[{code}] nao encontrado.")


def delete_by_id(con: sqlite3.Connection):
    product_id = ask_int("ID do produto (Enter para voltar): ", minimum=1, allow_blank=True)
    if product_id is None:
        return

    row = fetch_product_by_id(con, product_id)
    if not row:
        print(f"ID {product_id} nao encontrado.")
        return

    console.print(products_table([row]))
    if not ask_yes_no("Deletar este produto? O historico de vendas e mantido"):
        print("Cancelado.")
        return

    con.execute("DELETE FROM products WHERE id = ?", (product_id,))
    con.commit()
    print(f"ID {product_id} deletado.")


def list_all_products(con: sqlite3.Connection):
    rows = con.execute(f"SELECT {PRODUCT_COLUMNS} FROM products ORDER BY name").fetchall()
    if not rows:
        print("Nenhum produto cadastrado.")
        return

    console.print(products_table(rows))
    total_estoque = sum(r[3] * r[5] for r in rows)
    print(f"{len(rows)} produto(s) | Valor total em estoque: {fmt_money(total_estoque)}")


def search_by_name(con: sqlite3.Connection):
    term = ask_text("Buscar nome: ")
    rows = con.execute(
        f"SELECT {PRODUCT_COLUMNS} FROM products WHERE name LIKE ? ORDER BY name",
        (f"%{term}%",),
    ).fetchall()
    if not rows:
        print(f"Nenhum produto com '{term}'.")
        return
    console.print(products_table(rows, title=f"Busca: {term}"))


def edit_product(con: sqlite3.Connection):
    product_id = ask_int("ID do produto (Enter para voltar): ", minimum=1, allow_blank=True)
    if product_id is None:
        return

    row = fetch_product_by_id(con, product_id)
    if not row:
        print(f"ID {product_id} nao encontrado.")
        return

    console.print(products_table([row]))
    print("Enter mantem o valor atual.")
    _, _, name, price, price_unit, _, min_stock = row

    new_name = input(f"nome [{name}]: ").strip() or name

    while True:
        raw = input(f"preco [{fmt_money(price)}]: ").strip()
        if not raw:
            new_price = price
            break
        parsed = parse_money(raw)
        if parsed is not None:
            new_price = parsed
            break
        print("Valor invalido. Exemplo: 12,50")

    atual = fmt_money(price_unit) if price_unit is not None else "nenhum"
    while True:
        raw = input(f"preco unidade [{atual}] ('-' remove): ").strip()
        if not raw:
            new_price_unit = price_unit
            break
        if raw == "-":
            new_price_unit = None
            break
        parsed = parse_money(raw)
        if parsed is not None:
            new_price_unit = parsed
            break
        print("Valor invalido. Exemplo: 3,50")

    new_min_stock = ask_int(f"estoque minimo [{min_stock}]: ", minimum=0, default=min_stock)

    con.execute(
        "UPDATE products SET name = ?, price_cents = ?, unit_price_cents = ?, min_stock = ?"
        " WHERE id = ?",
        (new_name, new_price, new_price_unit, new_min_stock, product_id),
    )
    con.commit()
    print("Produto atualizado.")


def stock_update(con: sqlite3.Connection):
    product_id = ask_int("ID do produto (Enter para voltar): ", minimum=1, allow_blank=True)
    if product_id is None:
        return

    row = fetch_product_by_id(con, product_id)
    if not row:
        print(f"ID {product_id} nao encontrado.")
        return

    console.print(products_table([row]))
    added = ask_int("Quantas unidades deseja adicionar? ", minimum=1)
    con.execute("UPDATE products SET quantity = quantity + ? WHERE id = ?", (added, product_id))
    con.commit()
    print(f"Estoque atualizado: {row[5]} -> {row[5] + added}")


def low_stock(con: sqlite3.Connection):
    rows = con.execute(
        f"SELECT {PRODUCT_COLUMNS} FROM products WHERE quantity <= min_stock ORDER BY quantity, name"
    ).fetchall()
    if not rows:
        print("Nenhum produto com estoque baixo.")
        return
    console.print(products_table(rows, title="Estoque baixo"))


class StockError(Exception):
    pass


def record_sale(
        con: sqlite3.Connection,
        cart: list[dict],
        total: int,
        method: str,
        paid: int,
        change: int,
) -> int | None:
    try:
        cur = con.execute(
            "INSERT INTO sales (total_cents, payment_method, paid_cents, change_cents)"
            " VALUES (?, ?, ?, ?)",
            (total, method, paid, change),
        )
        sale_id = cur.lastrowid

        for item in cart:
            updated = con.execute(
                "UPDATE products SET quantity = quantity - ? WHERE id = ? AND quantity >= ?",
                (item["qtd"], item["id"], item["qtd"]),
            )
            if updated.rowcount != 1:
                raise StockError(item["name"])
            con.execute(
                "INSERT INTO sale_items (sale_id, product_id, product_code, product_name,"
                " unit_price_cents, quantity, subtotal_cents) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    sale_id,
                    item["id"],
                    item["code"],
                    item["name"],
                    item["price"],
                    item["qtd"],
                    item["subtotal"],
                ),
            )
        con.commit()
        return sale_id
    except StockError as e:
        con.rollback()
        print(f"Estoque insuficiente para '{e}'. Venda cancelada, nada foi alterado.")
    except sqlite3.Error as e:
        con.rollback()
        print(f"Erro ao registrar a venda: {e}. Nada foi alterado.")
    return None


def choose_payment(total: int) -> tuple[str, int, int]:
    for key, label in PAYMENT_METHODS.items():
        print(f"{key}) {label}")
    while True:
        choice = input("Forma de pagamento: ").strip()
        if choice in PAYMENT_METHODS:
            break
        print("Opcao invalida.")

    method = PAYMENT_METHODS[choice]
    if method != "Dinheiro":
        return method, total, 0

    while True:
        paid = ask_money("Valor recebido: ")
        if paid >= total:
            return method, paid, paid - total
        print(f"Valor insuficiente. Faltam {fmt_money(total - paid)}.")


def checkout(con: sqlite3.Connection):
    clear()
    cart: list[dict] = []

    while True:
        code = input("Codigo de barras (0 para finalizar/sair): ").strip()
        if code == "0":
            break
        if not code:
            continue

        product = con.execute(
            "SELECT id, code, name, price_cents, unit_price_cents, quantity"
            " FROM products WHERE code = ?",
            (code,),
        ).fetchone()
        if not product:
            print(f"[{code}] nao encontrado.")
            continue

        id_prod, cod, nome, preco, preco_un, estoque_atual = product

        qtd_no_carrinho = sum(item["qtd"] for item in cart if item["id"] == id_prod)
        disponivel = estoque_atual - qtd_no_carrinho
        if disponivel <= 0:
            print(f"Estoque esgotado para '{nome}'.")
            continue

        nome_item = nome
        if preco_un is not None and ask_yes_no(
                f"'{nome}' tem preco avulso ({fmt_money(preco_un)}). Vender por unidade"
        ):
            preco = preco_un
            nome_item = f"{nome} (un.)"

        qtd = ask_int(
            f"Quantidade ({nome} | Disp: {disponivel}): ", minimum=1, maximum=disponivel
        )

        cart.append(
            {
                "id": id_prod,
                "code": cod,
                "name": nome_item,
                "price": preco,
                "qtd": qtd,
                "subtotal": preco * qtd,
            }
        )

        clear()
        print_cart(cart)

    if not cart:
        return

    total = sum(item["subtotal"] for item in cart)
    if not ask_yes_no(f"Confirmar venda de {fmt_money(total)} e baixar estoque?"):
        print("Venda cancelada.")
        return

    method, paid, change = choose_payment(total)
    sale_id = record_sale(con, cart, total, method, paid, change)
    if sale_id is not None:
        print(f"Venda #{sale_id} concluida e estoque atualizado!")
        if change:
            print(f"Troco: {fmt_money(change)}")


def sales_report(con: sqlite3.Connection):
    day = ask_date("Data (Enter = hoje; AAAA-MM-DD ou DD/MM/AAAA): ")

    count, total = con.execute(
        "SELECT COUNT(*), COALESCE(SUM(total_cents), 0) FROM sales WHERE date(created_at) = ?",
        (day,),
    ).fetchone()
    if count == 0:
        print(f"Nenhuma venda em {day}.")
        return

    print(f"\nRelatorio de {day}")
    print(f"Vendas: {count} | Total: {fmt_money(total)} | Ticket medio: {fmt_money(total // count)}")

    por_pagamento = Table(title="Por forma de pagamento", header_style="bold cyan")
    por_pagamento.add_column("Forma")
    por_pagamento.add_column("Vendas", justify="right")
    por_pagamento.add_column("Total", justify="right")
    for method, qtd, subtotal in con.execute(
            "SELECT payment_method, COUNT(*), SUM(total_cents) FROM sales"
            " WHERE date(created_at) = ? GROUP BY payment_method ORDER BY SUM(total_cents) DESC",
            (day,),
    ):
        por_pagamento.add_row(method, str(qtd), fmt_money(subtotal))
    console.print(por_pagamento)

    top = Table(title="Mais vendidos", header_style="bold cyan")
    top.add_column("Produto")
    top.add_column("Qtd", justify="right")
    top.add_column("Total", justify="right")
    for nome, qtd, subtotal in con.execute(
            "SELECT i.product_name, SUM(i.quantity), SUM(i.subtotal_cents)"
            " FROM sale_items i JOIN sales s ON s.id = i.sale_id"
            " WHERE date(s.created_at) = ?"
            " GROUP BY i.product_name ORDER BY SUM(i.quantity) DESC LIMIT 5",
            (day,),
    ):
        top.add_row(escape(nome), str(qtd), fmt_money(subtotal))
    console.print(top)


def sales_history(con: sqlite3.Connection):
    rows = con.execute(
        "SELECT id, created_at, total_cents, payment_method FROM sales ORDER BY id DESC LIMIT 10"
    ).fetchall()
    if not rows:
        print("Nenhuma venda registrada.")
        return

    table = Table(title="Ultimas vendas", header_style="bold cyan")
    table.add_column("ID", justify="center")
    table.add_column("Data/hora")
    table.add_column("Total", justify="right")
    table.add_column("Pagamento")
    for sale_id, created_at, total, method in rows:
        table.add_row(str(sale_id), created_at, fmt_money(total), method)
    console.print(table)

    sale_id = ask_int("ID da venda para ver os itens (Enter para voltar): ", minimum=1, allow_blank=True)
    if sale_id is None:
        return

    sale = con.execute(
        "SELECT created_at, total_cents, payment_method, paid_cents, change_cents"
        " FROM sales WHERE id = ?",
        (sale_id,),
    ).fetchone()
    if not sale:
        print(f"Venda {sale_id} nao encontrada.")
        return

    created_at, total, method, paid, change = sale
    items = Table(title=f"Venda #{sale_id} - {created_at}", header_style="bold cyan")
    items.add_column("Codigo")
    items.add_column("Produto")
    items.add_column("Preco Un.", justify="right")
    items.add_column("Qtd", justify="right")
    items.add_column("Subtotal", justify="right")
    for code, nome, preco, qtd, subtotal in con.execute(
            "SELECT product_code, product_name, unit_price_cents, quantity, subtotal_cents"
            " FROM sale_items WHERE sale_id = ?",
            (sale_id,),
    ):
        items.add_row(escape(code), escape(nome), fmt_money(preco), str(qtd), fmt_money(subtotal))
    console.print(items)
    print(f"Total: {fmt_money(total)} | {method} | Pago: {fmt_money(paid)} | Troco: {fmt_money(change)}")


def banner() -> None:
    path_recurso("banner.txt")


MENU = {
    "1": ("Criar produto", insert_many_products),
    "2": ("Modo Bipador", bip),
    "3": ("Deletar produto", delete_by_id),
    "4": ("Listar produtos", list_all_products),
    "5": ("Checkout", checkout),
    "6": ("Atualizar estoque", stock_update),
    "7": ("Editar produto", edit_product),
    "8": ("Buscar por nome", search_by_name),
    "9": ("Estoque baixo", low_stock),
    "10": ("Relatorio de vendas", sales_report),
    "11": ("Historico de vendas", sales_history),
    "0": ("Sair", None),
}


def menu():
    print()
    for key, (label, _) in MENU.items():
        print(f"{key}) {label}")


def main():
    with closing(sqlite3.connect(DB_PATH)) as con:
        con.execute("PRAGMA foreign_keys = ON")
        migrate(con)

        try:
            while True:
                banner()
                menu()
                choice = input("Opcao: ").strip()

                if choice == "0":
                    break
                entry = MENU.get(choice)
                if entry is None:
                    print("Erro: opcao invalida.")
                    continue
                entry[1](con)
        except (KeyboardInterrupt, EOFError):
            print("Bye.")


if __name__ == "__main__":
    main()
