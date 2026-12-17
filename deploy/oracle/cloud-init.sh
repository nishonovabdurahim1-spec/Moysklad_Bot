#!/bin/bash
# Oracle Cloud -> Create instance -> Advanced options -> Management -> Initialization script
# ga shu faylni joylang. Faqat quyidagi qatordagi BU_YERGA... o'rniga Render API kalitingizni qo'ying
# (Render -> Account Settings -> API Keys -> Create API Key). Bot ishga tushgach, o'sha kalitni Render'da o'chirib qo'ying.
export RENDER_API_KEY='BU_YERGA_RENDER_API_KALITI'

curl -fsSL https://raw.githubusercontent.com/nishonovabdurahim1-spec/Moysklad_Bot/main/deploy/oracle/setup.sh -o /root/moysklad-setup.sh
bash /root/moysklad-setup.sh
