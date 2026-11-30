# Сервис заказа товаров

Backend для закупки товаров у нескольких поставщиков. Покупатель собирает одну корзину из предложений разных магазинов, выбирает адрес и оформляет заказ. Поставщик загружает прайс и управляет приёмом заказов.

Проект использует Python 3.12, Django, Django REST Framework и PostgreSQL 16. Зависимости указаны в `requirements.txt`. Письма отправляются через SMTP, прайсы загружаются из YAML. Celery включён в зависимости задания, но фоновые задачи в базовой части не используются.

## Запуск

Нужны Python 3.12 и работающий PostgreSQL. В каталоге проекта создайте окружение и установите зависимости:

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Создайте пользователя и базу через учётную запись администратора PostgreSQL:

```sql
CREATE USER orders WITH PASSWORD 'choose-a-database-password';
CREATE DATABASE orders OWNER orders;
```

В `.env` задайте `ORDERS_DB_NAME`, `ORDERS_DB_USER`, `ORDERS_DB_PASSWORD`, `ORDERS_DB_HOST` и `ORDERS_DB_PORT` для этой базы. Замените `DJANGO_SECRET_KEY` случайной строкой. Получить её можно командой:

```sh
python -c 'from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())'
```

Для доставки писем настройте SMTP в `.env`:

```dotenv
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=smtp.example.com
EMAIL_PORT=587
EMAIL_USE_TLS=True
EMAIL_HOST_USER=your-smtp-login
EMAIL_HOST_PASSWORD=your-smtp-password
DEFAULT_FROM_EMAIL=orders@example.com
ADMIN_EMAIL=admin@example.com
```

Замените значения настройками своего почтового сервера. `ADMIN_EMAIL` получает накладные. По умолчанию в `.env.example` выбран консольный backend: он только печатает письма в терминале, почта при этом не доставляется.

Примените миграции и запустите сервер:

```sh
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

API доступен по адресу `http://127.0.0.1:8000/api/v1/`. В конце путей из таблицы ниже слеш не нужен. Исключение: `password_reset/validate_token/`.

## API

Регистрация, подтверждение email, вход, восстановление пароля и каталог доступны без авторизации. Для остальных запросов передавайте заголовок `Authorization: Token <токен из ответа на вход>`.

| Метод | Путь после `/api/v1/` | Назначение |
| --- | --- | --- |
| POST | `user/register` | Регистрация |
| POST | `user/register/confirm` | Подтверждение email |
| POST | `user/login` | Вход, получение `Token` |
| GET, POST | `user/details` | Просмотр и изменение профиля |
| POST | `user/password_reset` | Письмо с токеном восстановления |
| POST | `password_reset/validate_token/` | Проверка токена восстановления |
| POST | `user/password_reset/confirm` | Новый пароль по токену |
| GET, POST, PUT, DELETE | `user/contact` | Адреса доставки |
| GET | `categories` | Категории |
| GET | `shops` | Магазины, принимающие заказы |
| GET | `products` | Предложения магазинов |
| GET | `products/<id>` | Предложение с характеристиками |
| GET, POST, PUT, DELETE | `basket` | Корзина |
| GET, POST | `order` | Список заказов и оформление корзины |
| GET | `order/<id>` | Детали заказа |
| PUT | `order/<id>` | Изменение статуса администратором |
| POST | `partner/update` | Импорт прайса поставщика |
| GET, POST | `partner/state` | Состояние приёма заказов |
| GET | `partner/orders` | Заказы с позициями поставщика |

Каталог принимает параметры `shop_id`, `category_id` и `search`. ID предложения в ответе `products` используется как `product_info` при добавлении в корзину. Вложенный `product.id` обозначает сам товар, это другой ID.

## Поставщик и прайс

Для регистрации поставщика передайте в `user/register` имя, фамилию, email, пароль, `type: "shop"` и `shop_name`. Подтвердите email и войдите так же, как покупатель. Название магазина должно совпадать с полем `shop` в прайсе.

Для исходного прайса задания используйте магазин `Связной`. Запрос с токеном его поставщика:

```sh
curl -X POST http://127.0.0.1:8000/api/v1/partner/update \
  -H 'Authorization: Token <токен поставщика>' \
  -H 'Content-Type: application/json' \
  -d '{"url":"https://raw.githubusercontent.com/netology-code/python-final-diplom/master/data/shop1.yaml"}'
```

Можно загрузить файл вместо URL: передайте его в поле `file` запроса `multipart/form-data`. Одновременно `url` и `file` передавать нельзя. Для URL разрешены публичные HTTP/HTTPS-адреса; адреса локальной и служебной сети отклоняются. Размер прайса ограничен 2 МБ.

Повторный импорт обновляет предложения. Исчезнувшие из прайса товары остаются в базе с нулевым остатком, чтобы сохранить ссылки из заказов.

Для загрузки локального файла без API есть команда:

```sh
python manage.py import_shop /absolute/path/shop1.yaml --email supplier@example.com
```

Если поставщика ещё нет, команда создаст его без рабочего пароля и без подтверждённого email. Для работы через API сначала зарегистрируйте и подтвердите поставщика, затем импортируйте с его email.

Приём заказов переключается запросом `POST partner/state` с `{"state": false}` или `{"state": true}`. В `partner/orders` поставщик видит только свои позиции и их сумму.

## Сценарий покупки

Все тела ниже передаются как JSON с заголовком `Content-Type: application/json`. После входа добавляйте заголовок авторизации. Числовые ID приведены для примера: подставляйте значения из ответов своего сервера.

1. Зарегистрируйтесь запросом `POST user/register`:

   ```json
   {"first_name":"Иван","last_name":"Петров","email":"buyer@example.com","password":"Choose-a-strong-password-742!"}
   ```

2. Получите письмо и отправьте `POST user/register/confirm`:

   ```json
   {"email":"buyer@example.com","token":"токен из письма"}
   ```

3. Выполните `POST user/login` с email и паролем. Сохраните поле `Token` из ответа.

4. Укажите телефон через `POST user/details`:

   ```json
   {"phone":"+79991234567"}
   ```

   Телефон хранится в профиле отдельно от адресов. При смене email потребуется новое подтверждение; при смене email или пароля прежний токен входа перестанет работать.

5. Получите каталог через `GET products`. Добавьте предложения двух магазинов запросом `POST basket`:

   ```json
   {"items":[{"product_info":1,"quantity":2},{"product_info":15,"quantity":1}]}
   ```

   Для этого у двух поставщиков должны быть загружены прайсы и включён приём заказов. Файл задания содержит только один магазин, прайс второго поставщика загружается отдельно.

   `GET basket` возвращает корзину и ID её позиций. `PUT basket` изменяет количество: `{"items":[{"id":1,"quantity":3}]}`. `DELETE basket` удаляет позиции: `{"items":[1]}`. Здесь `id` относится к позиции корзины, а не к предложению.

6. Создайте адрес запросом `POST user/contact`:

   ```json
   {"city":"Москва","street":"Лесная","house":"1","building":"","structure":"","apartment":"10"}
   ```

   Можно сохранить до пяти адресов. Для изменения передайте `id` и изменяемые поля в `PUT user/contact`. Для удаления используйте `DELETE user/contact` с `{"items":[1]}`.

7. Передайте ID корзины и адреса в `POST order`:

   ```json
   {"id":1,"contact":1}
   ```

   Заказ получит статус `new`. При оформлении проверяются текущие цены, остатки и приём заказов магазинами. Цены, названия, адрес и телефон сохраняются в заказе. Покупатель получает подтверждение, администратор получает накладную.

8. Проверьте заказ через `GET order` и `GET order/<id>`. Изменение или удаление адреса после оформления не меняет сохранённый адрес заказа.

Для восстановления пароля отправьте email в `POST user/password_reset`, затем токен из письма и новый `password` в `POST user/password_reset/confirm`. Токены подтверждения email и восстановления пароля действуют 24 часа.

Администратор входит через тот же `user/login`. Для изменения статуса передаёт `{"status":"sent"}` в `PUT order/<id>`. Доступные статусы: `new`, `confirmed`, `assembled`, `sent`, `delivered`, `canceled`. При изменении статуса покупателю отправляется письмо.

Если SMTP недоступен при отправке письма по заказу, заказ сохраняется, а письмо остаётся неотправленным в базе. После восстановления SMTP повторите отправку:

```sh
python manage.py retry_order_emails
```

## Проверка

Django создаёт отдельную тестовую базу. Для запуска тестов пользователю PostgreSQL нужно право `CREATEDB`, которое выдаётся администратором:

```sql
ALTER USER orders CREATEDB;
```

```sh
python -m pip check
python manage.py check
python manage.py makemigrations --check --dry-run
python manage.py migrate --check
python manage.py test backend
```

Тесты проверяют модели, импорт, регистрацию, права доступа, корзину, оформление, письма и одновременные запросы. Получение писем своим SMTP-сервером проверьте отдельно, выполнив сценарий покупки.
