from django import forms

from catalog.models import Category
from catalog.services import PRICE_INVALID_MESSAGE, STOCK_INVALID_MESSAGE
from core.persian import normalize_digits, parse_whole_number


class SellerApplicationForm(forms.Form):
    store_name = forms.CharField(max_length=200, label='نام فروشگاه')
    description = forms.CharField(
        required=False,
        widget=forms.Textarea,
        label='توضیحات (اختیاری)',
        help_text='اگر دستهٔ «سایر» را انتخاب کردید، لطفاً در اینجا کسب‌وکارتان را کوتاه توضیح دهید؛ این فیلد در هر حال اختیاری است.',
    )
    activity_category = forms.ChoiceField(label='دسته‌بندی فعالیت')
    dorm_building = forms.CharField(max_length=100, label='خوابگاه/ساختمان')
    terms_accepted = forms.BooleanField(label='پذیرش شرایط')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cats = Category.objects.filter(is_active=True).order_by('sort_order', 'name')
        self.fields['activity_category'].choices = [('', 'انتخاب کنید')] + [(c.name, c.name) for c in cats]

    def clean_dorm_building(self):
        # normalization of digits handled in view/service; enforce length/trim
        v = (self.cleaned_data.get('dorm_building') or '').strip()
        if not v:
            raise forms.ValidationError('این فیلد الزامی است.')
        if len(v) > 100:
            raise forms.ValidationError('حداکثر ۱۰۰ نویسه.')
        return v


class StoreForm(forms.Form):
    name = forms.CharField(
        max_length=200,
        label='نام فروشگاه',
        error_messages={
            'required': 'نام فروشگاه الزامی است.',
            'max_length': 'نام فروشگاه حداکثر ۲۰۰ نویسه است.',
        },
    )
    description = forms.CharField(required=False, widget=forms.Textarea, label='توضیحات')
    category = forms.ChoiceField(label='دسته‌بندی')
    delivery_instructions = forms.CharField(required=False, widget=forms.Textarea, label='دستورالعمل تحویل')
    delivery_contact = forms.CharField(required=False, max_length=200, label='راه تماس تحویل (اختیاری)')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cats = Category.objects.filter(is_active=True).order_by('sort_order', 'name')
        self.fields['category'].choices = [('', 'انتخاب کنید')] + [(str(c.id), c.name) for c in cats]

    def clean_name(self):
        value = (self.cleaned_data.get('name') or '').strip()
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise forms.ValidationError('نام فروشگاه نویسهٔ نامعتبر دارد.')
        return value


class ProductForm(forms.Form):
    name = forms.CharField(max_length=200, label='نام محصول')
    category = forms.ChoiceField(label='دسته‌بندی')
    description = forms.CharField(required=False, widget=forms.Textarea, label='توضیحات')
    price = forms.CharField(
        label='قیمت (ریال)',
        error_messages={'required': 'قیمت الزامی است.'},
        widget=forms.TextInput(attrs={
            'inputmode': 'numeric', 'autocomplete': 'off',
            'data-whole-number': 'price',
        }),
    )
    unit = forms.CharField(required=False, max_length=15, label='واحد (اختیاری، مثلاً دانه یا بسته)')
    badge = forms.CharField(required=False, max_length=20, label='برچسب کوتاه (اختیاری)')
    stock_on_hand = forms.CharField(
        label='موجودی فیزیکی',
        error_messages={'required': 'موجودی فیزیکی الزامی است؛ فقط عدد صحیح غیرمنفی بنویس.'},
        help_text='فقط عدد صحیح غیرمنفی (مثلاً ۵)؛ واحد را در فیلد «واحد» بنویس.',
        widget=forms.TextInput(attrs={
            'inputmode': 'numeric', 'autocomplete': 'off',
            'data-whole-number': 'stock',
        }),
    )
    is_active = forms.BooleanField(required=False, initial=True, label='فعال')

    def clean_unit(self):
        return (self.cleaned_data.get('unit') or '').strip()

    def clean_badge(self):
        return (self.cleaned_data.get('badge') or '').strip()

    def clean_price(self):
        raw = (self.cleaned_data.get('price') or '').strip()
        if normalize_digits(raw).strip().startswith('-'):
            raise forms.ValidationError(PRICE_INVALID_MESSAGE)
        try:
            price = parse_whole_number(raw)
        except ValueError:
            raise forms.ValidationError(PRICE_INVALID_MESSAGE)
        if price <= 0:
            raise forms.ValidationError('قیمت باید بزرگ‌تر از صفر باشد.')
        return price

    def clean_stock_on_hand(self):
        raw = (self.cleaned_data.get('stock_on_hand') or '').strip()
        if normalize_digits(raw).strip().startswith('-'):
            raise forms.ValidationError('موجودی فیزیکی نمی‌تواند منفی باشد.')
        try:
            return parse_whole_number(raw)
        except ValueError:
            raise forms.ValidationError(STOCK_INVALID_MESSAGE)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cats = Category.objects.filter(is_active=True).order_by('sort_order', 'name')
        self.fields['category'].choices = [('', 'انتخاب کنید')] + [(str(c.id), c.name) for c in cats]


class AdminCategoryForm(forms.Form):
    name = forms.CharField(max_length=200, label='نام')
    is_active = forms.BooleanField(required=False, initial=True, label='فعال')
    sort_order = forms.IntegerField(initial=0, label='ترتیب')
