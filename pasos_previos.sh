# ACTIVAR ENTORNO PRUEBAS
python -m venv .venv
.\venv\Scripts\Activate.ps1

# SETEAR VARIABLES DE ENTORNO 
$env:FLASK_APP = "app.py"
$env:FLASK_DEBUG = "1" 

# loguear en consola de html + javascript 
console.log(`Iniciando abrirFacturacion para ID: ${id}, Cliente: ${cliente}`);

# DB 
# Initialize Migrations:
flask db init
# Generate the first schema script:
flask db migrate -m "initial ot_planning setup"
# Create the database file:
flask db upgrade

# EN CASO QUE HAYA UN DESFASAJE Y NO HAGA FALTA HACER MIGRATE/UPGRADE
flask db stamp head




# CREAR UN USUARIO INICIAL EN LA BASE
from app import app, db
from models import User
with app.app_context():
     u = User(username='admin')
     u.set_password('password123')
     db.session.add(u)
     db.session.commit()
 
# SETEAR USUARIO ADMIN 
python -c "
from app import app, db; 
from models import User; 
with app.app_context(): 
     u = User.query.filter_by(username='admin').first(); 
     u.is_admin = True; 
     db.session.commit(); 
     print('Admin privileges granted!')"

# LIMPIAR CLIENTES
python -c "from app import app, db; from models import Cliente, Ubicacion; \
with app.app_context(): \
    Ubicacion.query.delete(); \
    Cliente.query.delete(); \
    db.session.commit(); \
    print('Todos los clientes y ubicaciones han sido eliminados.')"

# ACTUALIZAR MASIVAMENTE
flask shell
from app import app, db
from models import Cliente
# 1. Filtramos los clientes que tienen 'BOTH' (insensible a mayúsculas por seguridad)
target_clients = Cliente.query.filter(Cliente.tipo_contrato.ilike('BOTH'))

# 2. Contamos antes de actualizar para estar seguros
count = target_clients.count()
print(f"Se encontraron {count} registros para actualizar.")

# 3. Realizamos la actualización masiva
target_clients.update({Cliente.tipo_contrato: 'PROVEEDORES'}, synchronize_session=False)

# 4. Guardamos los cambios
db.session.commit()
print("Actualización completada exitosamente.")

# Salir del shell
exit()


Workflow from this point on
First-time setup on a fresh environment:
bashflask db migrate -m "initial schema"   # generates migration script from your models
flask db upgrade                        # applies it → creates all tables
Every time you add/change a model:
bash# After editing models.py:
flask db migrate -m "add column X to table Y"
flask db upgrade
On staging, after merging from dev:
bashgit checkout staging
git merge dev
$env:FLASK_ENV="staging"; .\venv\Scripts\flask.exe db upgrade     # applies any new migrations to staging DB
On production:
bashgit checkout main
git merge staging
$env:FLASK_ENV="production"; .\venv\Scripts\flask.exe db upgrade  # same migration files, different DB


# Daily dev work
git checkout dev
# ... make changes ...
git add . && git commit -m "feat: add route generation logic"
git push origin dev

# Ready to test in staging
git checkout staging
git merge dev
git push origin staging
# Test at localhost:5001 — if it looks good:

# Ready for production
git checkout main
git merge staging
git push origin main
# Deploy from main

$env:FLASK_ENV="staging"; .\venv\Scripts\flask.exe run --debug --port=5000 --host=0.0.0.0

$env:FLASK_ENV="development"; .\venv\Scripts\flask.exe run --debug --port=6000 --host=0.0.0.0

GitHub main branch
       ↓  (git pull on server)
Ubuntu VPS (DigitalOcean/Hetzner, ~$6/mo)
       ↓
Gunicorn (runs Flask as WSGI, not flask run)
       ↓
Nginx (reverse proxy, handles HTTPS)
       ↓
PostgreSQL (replaces SQLite for production)


# ejecutar en powershell para iniciar en staging:
$env:FLASK_ENV="staging"; .\venv\Scripts\flask.exe 

Quick reference card	
	
Situation	| Command
Fresh environment, first time	| flask db upgrade
Added/changed a model	| flask db migrate -m "description" then flask db upgrade
Apply dev changes to staging	| git merge dev then $env:FLASK_ENV="staging"; .\venv\Scripts\flask.exe db upgrade
Something went wrong, roll back	| flask db downgrade
See current migration state	| flask db current
See migration history	| flask db history


                                                                                                              
$env:FLASK_ENV="staging"; python.exe .\carga_masiva_clientes.py .\data-clientes.csv                                                                                              
$env:FLASK_ENV="staging"; python.exe .\carga_masiva_proveedores.py .\data-proveedores.csv                                                                                        
$env:FLASK_ENV="staging"; python.exe .\carga_masiva_feriados.py            

$env:FLASK_ENV = "staging"                                                                                                                             
python.exe .\carga_masiva_clientes.py .\data-clientes.csv                                                                                              
python.exe .\carga_masiva_proveedores.py .\data-proveedores.csv                                                                                        
python.exe .\carga_masiva_feriados.py                                                                                                                  
python.exe .\carga_masiva_detalles_ubicaciones.py   

https://www.ueno.com.py/beneficio-byc/jul2026/primera-compra/
https://www.ueno.com.py/beneficio-byc/ene2026/jubilados-td/