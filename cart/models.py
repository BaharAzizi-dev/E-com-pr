from django.db import models


class Cart(models.Model):
    user = models.OneToOneField('core.User', on_delete=models.CASCADE, db_column='user_id', related_name='cart')
    store = models.ForeignKey('core.Store', on_delete=models.CASCADE, db_column='store_id', related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'cart'
        managed = False

    def __str__(self):
        return f'cart {self.id} (store {self.store_id})'


class CartItem(models.Model):
    pk = models.CompositePrimaryKey('cart', 'product')

    cart = models.ForeignKey(Cart, on_delete=models.CASCADE, db_column='cart_id', related_name='items')
    product = models.ForeignKey('core.Product', on_delete=models.CASCADE, db_column='product_id', related_name='+')
    quantity = models.IntegerField()

    class Meta:
        db_table = 'cart_item'
        managed = False

    def __str__(self):
        return f'{self.quantity} x product {self.product_id}'
