from django import forms

from catalog.models import Category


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
    name = forms.CharField(max_length=200, label='نام فروشگاه')
    description = forms.CharField(required=False, widget=forms.Textarea, label='توضیحات')
    category = forms.ChoiceField(label='دسته‌بندی')
    delivery_instructions = forms.CharField(required=False, widget=forms.Textarea, label='دستورالعمل تحویل')
    delivery_contact = forms.CharField(required=False, max_length=200, label='راه تماس تحویل (اختیاری)')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cats = Category.objects.filter(is_active=True).order_by('sort_order', 'name')
        self.fields['category'].choices = [('', 'انتخاب کنید')] + [(str(c.id), c.name) for c in cats]


class ProductForm(forms.Form):
    name = forms.CharField(max_length=200, label='نام محصول')
    category = forms.ChoiceField(label='دسته‌بندی')
    description = forms.CharField(required=False, widget=forms.Textarea, label='توضیحات')
    price = forms.CharField(label='قیمت (ریال)')
    unit = forms.CharField(required=False, max_length=15, label='واحد (اختیاری، مثلاً دانه یا بسته)')
    badge = forms.CharField(required=False, max_length=20, label='برچسب کوتاه (اختیاری)')
    stock_on_hand = forms.CharField(label='موجودی فیزیکی')
    is_active = forms.BooleanField(required=False, initial=True, label='فعال')

    def clean_unit(self):
        return (self.cleaned_data.get('unit') or '').strip()

    def clean_badge(self):
        return (self.cleaned_data.get('badge') or '').strip()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cats = Category.objects.filter(is_active=True).order_by('sort_order', 'name')
        self.fields['category'].choices = [('', 'انتخاب کنید')] + [(str(c.id), c.name) for c in cats]


class AdminCategoryForm(forms.Form):
    name = forms.CharField(max_length=200, label='نام')
    is_active = forms.BooleanField(required=False, initial=True, label='فعال')
    sort_order = forms.IntegerField(initial=0, label='ترتیب')
