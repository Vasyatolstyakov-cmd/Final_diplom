import ipaddress
import socket
from urllib.parse import urljoin, urlsplit

import requests
from requests.adapters import HTTPAdapter
from rest_framework.exceptions import ValidationError
from urllib3 import HTTPConnectionPool, HTTPSConnectionPool


class PriceAdapter(HTTPAdapter):
    def __init__(self, url, address):
        super().__init__()
        parsed = urlsplit(url)
        if parsed.scheme == "https":
            self.pool = HTTPSConnectionPool(
                address,
                port=parsed.port or 443,
                assert_hostname=parsed.hostname,
                server_hostname=parsed.hostname,
            )
        else:
            self.pool = HTTPConnectionPool(address, port=parsed.port or 80)

    def get_connection(self, url, proxies=None):
        return self.pool

    def close(self):
        self.pool.close()
        super().close()


def public_address(url):
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme not in {"https", "http"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or len(url) > 2048
        ):
            raise ValueError
        addresses = socket.getaddrinfo(
            parsed.hostname,
            parsed.port or (443 if parsed.scheme == "https" else 80),
            type=socket.SOCK_STREAM,
        )
    except (ValueError, OSError) as error:
        raise ValidationError({"url": "Не удалось проверить адрес прайса"}) from error
    if not addresses or any(
        not ipaddress.ip_address(row[4][0]).is_global for row in addresses
    ):
        raise ValidationError(
            {"url": "Загрузка из локальной или служебной сети запрещена"}
        )
    return addresses[0][4][0]


def download_price_list(url):
    for _ in range(4):
        address = public_address(url)
        parsed = urlsplit(url)
        # Соединение устанавливается с проверенным IP, сертификат проверяется для исходного домена.
        with requests.Session() as session:
            session.trust_env = False
            session.mount(parsed.scheme + "://", PriceAdapter(url, address))
            try:
                with session.get(
                    url,
                    headers={"Host": parsed.netloc},
                    allow_redirects=False,
                    timeout=(5, 15),
                    stream=True,
                ) as response:
                    if response.status_code in {301, 302, 303, 307, 308}:
                        location = response.headers.get("Location")
                        if not location:
                            raise ValidationError(
                                {"url": "В перенаправлении отсутствует адрес"}
                            )
                        url = urljoin(url, location)
                        continue
                    response.raise_for_status()
                    content = bytearray()
                    for chunk in response.iter_content(65536):
                        content.extend(chunk)
                        if len(content) > 2 * 1024 * 1024:
                            raise ValidationError(
                                {"url": "Размер прайса превышает 2 МБ"}
                            )
                    return bytes(content), url
            except requests.RequestException as error:
                raise ValidationError({"url": "Не удалось загрузить прайс"}) from error
    raise ValidationError({"url": "Слишком много перенаправлений"})
