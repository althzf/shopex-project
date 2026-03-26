from flask import Flask, render_template, request, redirect, session, flash
import sqlite3, os
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
import matplotlib.pyplot as plt
import io
import base64
app = Flask(__name__)
app.secret_key = "secret123"

app.config["UPLOAD_FOLDER"] = "static/uploads"
os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)


def get_db():
    return sqlite3.connect("bookstore.db")


# ---------- HOME (Marketplace for everyone) ----------
@app.route("/")
def index():

    db = get_db()
    db.row_factory = sqlite3.Row

    if session.get("role") == "seller":
        products = db.execute("""
            SELECT p.*,
                   ROUND(AVG(r.rating),1) AS avg_rating,
                   COUNT(r.id) AS review_count
            FROM products p
            LEFT JOIN reviews r ON p.id = r.product_id
            WHERE p.user_id=?
            GROUP BY p.id
        """, (session["user_id"],)).fetchall()
    else:
        products = db.execute("""
            SELECT p.*,
                   ROUND(AVG(r.rating),1) AS avg_rating,
                   COUNT(r.id) AS review_count
            FROM products p
            LEFT JOIN reviews r ON p.id = r.product_id
            GROUP BY p.id
        """).fetchall()

    db.close()
    return render_template("index.html", products=products)


# ---------- PUBLIC PRODUCT PAGE ----------
@app.route("/product/<int:id>", methods=["GET", "POST"])
def product(id):

    db = get_db()
    db.row_factory = sqlite3.Row

    # Create visits table if not exists
    db.execute("""
CREATE TABLE IF NOT EXISTS product_visits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER,
    visited_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
)
""")

# Insert visit record
    db.execute(
    "INSERT INTO product_visits (product_id) VALUES (?)",
    (id,)
)

    db.commit()

    # If review submitted
    if request.method == "POST" and session.get("user_id"):
        rating = int(request.form["rating"])
        comment = request.form["comment"]

        db.execute("""
            INSERT INTO reviews (product_id, user_id, rating, comment)
            VALUES (?, ?, ?, ?)
        """, (id, session["user_id"], rating, comment))

        db.commit()
        return redirect(f"/product/{id}")

    # Get product
    p = db.execute(
        "SELECT * FROM products WHERE id=?",
        (id,)
    ).fetchone()

    # Get reviews with user info
    reviews = db.execute("""
        SELECT reviews.*, users.name, users.role
        FROM reviews
        JOIN users ON reviews.user_id = users.id
        WHERE product_id=?
        ORDER BY created_at DESC
    """, (id,)).fetchall()

    db.close()

    return render_template("product.html", p=p, reviews=reviews)


# ---------- REGISTER ----------
@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form["name"]
        email = request.form["email"]
        password = request.form["password"]
        role = request.form["role"]  # buyer or seller

        hashed = generate_password_hash(password)

        db = get_db()

        existing = db.execute(
            "SELECT id FROM users WHERE email=?",
            (email,)
        ).fetchone()

        if existing:
            db.close()
            flash("Email already registered")
            return redirect("/register")

        db.execute(
            "INSERT INTO users (name, email, password, role) VALUES (?, ?, ?, ?)",
            (name, email, hashed, role)
        )

        db.commit()
        db.close()

        flash("Registration successful. Please login.")
        return redirect("/login")

    return render_template("register.html")


# ---------- LOGIN ----------
@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form["email"]
        password = request.form["password"]

        db = get_db()
        user = db.execute(
            "SELECT * FROM users WHERE email=?",
            (email,)
        ).fetchone()
        db.close()

        if user and check_password_hash(user[3], password):
            session["user_id"] = user[0]
            session["name"] = user[1]
            session["role"] = user[4]   # store role

            if user[4] == "seller":
                return redirect("/seller-dashboard")
            else:
                return redirect("/")

        flash("Invalid email or password")

    return render_template("login.html")


# ---------- LOGOUT ----------
@app.route("/logout")
def logout():
    session.clear()
    return redirect("/")


# ---------- SELLER DASHBOARD ----------
@app.route("/seller-dashboard")
def seller_dashboard():
    if not session.get("user_id") or session.get("role") != "seller":
        return redirect("/login")

    db = get_db()
    products = db.execute(
        "SELECT * FROM products WHERE user_id=?",
        (session["user_id"],),
    ).fetchall()
    db.close()

    return render_template("my_products.html", products=products)

# ---------- ADD TO CART ----------
@app.route("/add-to-cart/<int:product_id>", methods=["POST"])
def add_to_cart(product_id):

    # must be logged in
    if not session.get("user_id"):
        return redirect("/login")

    # ONLY buyers allowed
    if session.get("role") != "buyer":
        flash("Only buyers can add items to cart")
        return redirect(request.referrer)

    qty = int(request.form.get("qty", 1))
    buy_now = request.form.get("buy_now")

    if "cart" not in session:
        session["cart"] = {}

    cart = session["cart"]
    product_id = str(product_id)

    if product_id in cart:
        cart[product_id] += qty
    else:
        cart[product_id] = qty

    session["cart"] = cart

    if buy_now:
        return redirect("/cart")

    flash("Product added to cart successfully ✅")
    return redirect(request.referrer)

# ---------- CART PAGE ----------
@app.route("/cart")
def cart():

    cart = session.get("cart", {})

    db = get_db()
    db.row_factory = sqlite3.Row

    items = []
    total = 0

    for pid, qty in cart.items():

        product = db.execute(
            "SELECT * FROM products WHERE id=?",
            (pid,)
        ).fetchone()

        if product:
            price = product["offer_price"] if product["offer_price"] else product["price"]
            subtotal = price * qty
            total += subtotal

            items.append({
                "product": product,
                "qty": qty,
                "subtotal": subtotal
            })

    db.close()

    return render_template("cart.html", items=items, total=total)


# ---------- CREATE PRODUCT (SELLER ONLY) ----------
@app.route("/create-product", methods=["GET", "POST"])
def create_product():
    if not session.get("user_id") or session.get("role") != "seller":
        return "Access denied"

    if request.method == "POST":
        title = request.form["title"]
        price = float(request.form["price"])
        offer_price = request.form.get("offer_price")
        offer_price = float(offer_price) if offer_price else None
        desc = request.form["description"]

        file = request.files["image"]
        filename = None

        if file and file.filename:
            filename = secure_filename(file.filename)
            file.save(os.path.join(app.config["UPLOAD_FOLDER"], filename))

        db = get_db()
        db.execute("""
            INSERT INTO products (user_id, title, image, price, offer_price, description)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (session["user_id"], title, filename, price, offer_price, desc))
        db.commit()
        db.close()

        return redirect("/seller-dashboard")

    return render_template("create_product.html")

@app.route("/seller-analytics")
def seller_analytics():

    if session.get("role") != "seller":
        return "Access denied"

    db = get_db()
    db.row_factory = sqlite3.Row

    seller_id = session["user_id"]

    products = db.execute("""
        SELECT p.id, p.title,
               COUNT(DISTINCT v.id) AS visits,
               COUNT(DISTINCT r.id) AS reviews,
               ROUND(AVG(r.rating),1) AS avg_rating
        FROM products p
        LEFT JOIN product_visits v ON p.id = v.product_id
        LEFT JOIN reviews r ON p.id = r.product_id
        WHERE p.user_id=?
        GROUP BY p.id
    """, (seller_id,)).fetchall()

    db.close()

    # Graph for visits
    names = [p["title"] for p in products]
    visits = [p["visits"] for p in products]

    plt.figure(figsize=(8,5))
    plt.bar(names, visits)
    plt.xticks(rotation=45)
    plt.title("Visits Per Product")
    plt.tight_layout()

    img = io.BytesIO()
    plt.savefig(img, format="png")
    img.seek(0)
    graph = base64.b64encode(img.getvalue()).decode()

    return render_template("seller_analytics.html",
                           products=products,
                           graph=graph)

@app.route("/product-analytics/<int:product_id>")
def product_analytics(product_id):

    if session.get("role") != "seller":
        return "Access denied"

    db = get_db()
    db.row_factory = sqlite3.Row

    product = db.execute("""
        SELECT * FROM products
        WHERE id=? AND user_id=?
    """, (product_id, session["user_id"])).fetchone()

    if not product:
        db.close()
        return "Not found"

    visits = db.execute("""
        SELECT COUNT(*) FROM product_visits
        WHERE product_id=?
    """, (product_id,)).fetchone()[0]

    reviews = db.execute("""
        SELECT COUNT(*) FROM reviews
        WHERE product_id=?
    """, (product_id,)).fetchone()[0]

    avg_rating = db.execute("""
        SELECT ROUND(AVG(rating),1)
        FROM reviews WHERE product_id=?
    """, (product_id,)).fetchone()[0]

    # Fetch all reviews for this product
    review_list = db.execute("""
    SELECT r.comment, r.rating, u.name, u.role
    FROM reviews r
    JOIN users u ON r.user_id = u.id
    WHERE r.product_id=?
    ORDER BY r.id DESC
""", (product_id,)).fetchall()

    db.close()

    return render_template("product_analytics.html",
                       product=product,
                       visits=visits,
                       reviews=reviews,
                       avg_rating=avg_rating,
                       review_list=review_list)


# ---------- EDIT PRODUCT (SELLER ONLY) ----------
@app.route("/edit-product/<int:product_id>", methods=["GET", "POST"])
def edit_product(product_id):

    if not session.get("user_id") or session.get("role") != "seller":
        return "Access denied"

    db = get_db()

    product = db.execute(
        "SELECT * FROM products WHERE id=? AND user_id=?",
        (product_id, session["user_id"])
    ).fetchone()

    if not product:
        db.close()
        return "Product not found or unauthorized", 404

    if request.method == "POST":
        title = request.form["title"]
        price = request.form["price"]
        offer_price = request.form.get("offer_price") or None
        description = request.form["description"]

        image = request.files.get("image")

        if image and image.filename != "":
            filename = secure_filename(image.filename)
            image.save(os.path.join(app.config["UPLOAD_FOLDER"], filename))

            db.execute("""
                UPDATE products
                SET title=?, price=?, offer_price=?, description=?, image=?
                WHERE id=? AND user_id=?
            """, (title, price, offer_price, description,
                  filename, product_id, session["user_id"]))
        else:
            db.execute("""
                UPDATE products
                SET title=?, price=?, offer_price=?, description=?
                WHERE id=? AND user_id=?
            """, (title, price, offer_price, description,
                  product_id, session["user_id"]))

        db.commit()
        db.close()
        return redirect("/seller-dashboard")

    db.close()
    return render_template("edit_product.html", p=product)


# ---------- DELETE PRODUCT (SELLER ONLY) ----------
@app.route("/delete-product/<int:id>", methods=["POST"])
def delete_product(id):
    if not session.get("user_id") or session.get("role") != "seller":
        return "Access denied"

    db = get_db()
    product = db.execute(
        "SELECT image, user_id FROM products WHERE id=?", (id,)
    ).fetchone()

    if not product:
        db.close()
        return redirect("/seller-dashboard")

    image, owner = product

    if owner != session["user_id"]:
        db.close()
        return "Access denied"

    db.execute("DELETE FROM products WHERE id=?", (id,))
    db.commit()
    db.close()

    if image:
        path = os.path.join(app.config["UPLOAD_FOLDER"], image)
        if os.path.exists(path):
            os.remove(path)

    return redirect("/seller-dashboard")


# ---------- REMOVE FROM CART ----------
@app.route("/remove-from-cart/<int:product_id>", methods=["POST"])
def remove_from_cart(product_id):

    cart = session.get("cart", {})

    product_id = str(product_id)

    if product_id in cart:
        cart.pop(product_id)

    session["cart"] = cart
    return redirect("/cart")


if __name__ == "__main__":
    app.run(debug=True)