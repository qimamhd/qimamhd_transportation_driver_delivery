# تحديد معدل الطلبات لـ API السائقين (Nginx)

> ملف شرح فقط. يطبّقه مسؤول السيرفر بعد أخذ نسخة من إعداد Nginx.

الحماية الحالية داخل Odoo تقفل **الحساب** بعد 5 محاولات خاطئة لمدة 15 دقيقة.
هذا الإعداد يضيف حدًا لكل **عنوان IP** على مسارات الدخول، فيمنع تجربة أرقام هويات كثيرة من نفس الجهاز.

## 1) داخل `http { ... }` في `nginx.conf`
```nginx
limit_req_zone $binary_remote_addr zone=driver_login:10m rate=10r/m;
limit_req_zone $binary_remote_addr zone=driver_api:10m  rate=120r/m;
limit_req_status 429;
```

## 2) داخل `server { ... }` الخاص بموقع Odoo (قبل `location /`)
```nginx
# الدخول وربط الجهاز: 10 طلبات بالدقيقة لكل IP، مع سماح بدفعة 5
location ~ ^/api/driver/v1/(login|biometric/login|change-password|device-pairing/|device-approval/) {
    limit_req zone=driver_login burst=5 nodelay;
    proxy_pass http://odoo;            # نفس upstream المستخدم في location /
    include /etc/nginx/proxy_params;   # أو نفس proxy_set_header الموجودة
}

# باقي API السائقين: حد عام أعلى
location /api/driver/v1/ {
    limit_req zone=driver_api burst=60 nodelay;
    proxy_pass http://odoo;
    include /etc/nginx/proxy_params;
}
```
- غيّر `http://odoo` وسطور الـ proxy لتطابق ما هو موجود في `location /` عندكم.
- لو Nginx خلف Cloudflare أو موزع حمل، استخدم `real_ip_header` حتى يكون `$binary_remote_addr` هو IP الجوال الحقيقي، وإلا كل السائقين يُحسبون IP واحد.
- المسارات مأخوذة من الموديول: login و biometric/login و change-password و device-pairing و device-approval.

## 3) التطبيق والتجربة
```bash
sudo nginx -t && sudo systemctl reload nginx
```
تجربة: أكثر من 15 طلب دخول خلال دقيقة من نفس الجهاز ← يرجع `429`.

**التراجع:** حذف السطور وإعادة `nginx -t` ثم `reload`.
